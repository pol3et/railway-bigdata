"""Bounded checkpoint collection. Six publisher captures; no roll-ups or models."""

from datetime import UTC, datetime

from psycopg.rows import tuple_row

from .adapter import StatisticsAdapter, continuations_for
from .fetch import fetch_complete
from .parser import (
    VERSION,
    SchemaDrift,
    parse_bytes,
    read_toc,
    reconcile,
    structure_codes,
)
from .service import pause_source, publish_batch, source_specs


def collect_slice(db, store, gateway, *, actor_context, enqueue=None):
    manifest = {
        "slice": "checkpoint-statistics",
        "captured_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "ok": True,
        "captures": [],
        "datasets": {},
        "reconciliation": {},
        "drift": [],
        "failures": [],
        "continuations": [],
    }
    for spec in source_specs():
        with db.cursor(row_factory=tuple_row) as cur:
            source_id = cur.execute(
                "SELECT id FROM raw.source WHERE source_key=%s", (spec["source_key"],)
            ).fetchone()[0]
        adapter = StatisticsAdapter(source_id)
        toc = {}
        structures = {}
        batches = {}
        captures = {}
        data_urls = {}
        retained = {}
        try:
            # Finish and validate the metadata/data of one source before any of
            # its readings are published. An invalid TOC cannot publish numbers.
            def capture(ref, source_id=source_id):
                outcome = gateway.fetch(ref, source_id=str(source_id), trigger="manual")
                sha = outcome.get("artifact_sha")
                if not sha or outcome["kind"] not in (
                    "new_bytes",
                    "unchanged_hash",
                    "not_modified",
                ):
                    raise RuntimeError(
                        "STATISTICS_FETCH_FAILED:"
                        + str(outcome.get("error_code", "unknown"))
                    )
                fetch_id = outcome.get("fetch_id")
                if not fetch_id:
                    raise RuntimeError("STATISTICS_CAPTURE_ID_MISSING")
                capture = {
                    "source_id": str(source_id),
                    "item_key": ref["item_key"],
                    "url": ref["url"],
                    "params": ref["params"],
                    "sha256": sha,
                    "byte_count": outcome["byte_count"],
                    "fetch_id": str(fetch_id),
                    "outcome": outcome["kind"],
                }
                manifest["captures"].append(capture)
                with store.open(
                    sha,
                    {
                        "purpose": "statistics_collection",
                        "actor_context": actor_context,
                    },
                ) as stream:
                    data = stream.read()
                return capture, data

            for ref in adapter.discover(None, spec, None):
                captured, data = fetch_complete(capture, ref)
                fetch_id = captured["fetch_id"]
                dataset, kind = ref["item_key"].split(":", 1)
                retained[(dataset, kind)] = captured["sha256"]
                if kind == "toc":
                    toc = read_toc(data)
                elif kind == "structure":
                    codes = structure_codes(data, dataset)
                    if not codes:
                        raise SchemaDrift("Referenced codelists absent")
                    structures[dataset] = len(codes)
                else:
                    batch = parse_bytes(data, dataset)
                    batches[dataset] = batch
                    captures[dataset] = fetch_id
                    data_urls[dataset] = ref["url"]
            for dataset, batch in batches.items():
                if dataset != "sza0016":
                    if dataset not in toc or dataset not in structures:
                        raise SchemaDrift("Required statistics metadata missing")
                    check = reconcile(batch, toc[dataset]["values"])
                    manifest["reconciliation"][dataset] = check
                    if not check["matches"]:
                        raise SchemaDrift("TOC value count differs from captured data")
                else:
                    manifest["reconciliation"][dataset] = reconcile(
                        batch, batch.counters["source_values"]
                    )
            published = {}
            source_continuations = []
            source_drift = []
            with db.transaction():
                for dataset, batch in batches.items():
                    from railway_engine.documents.publication.lineage import (
                        register_capture_inputs,
                        input_entry,
                    )

                    extras = []
                    for (key, kind), sha in retained.items():
                        if kind == "toc" or (key == dataset and kind == "structure"):
                            extras.append(
                                input_entry(sha, "structure", "sha256:" + sha)
                            )
                            if kind == "structure":
                                extras.append(
                                    input_entry(sha, "codes", "sha256:" + sha)
                                )
                    input_sha = register_capture_inputs(
                        db,
                        store,
                        source_id=source_id,
                        sha=batch.artifact_sha,
                        processor_key="acq.stats_parse@1",
                        processor_version=VERSION,
                        settings={
                            "dataset": dataset,
                            "config_digest": batch.config_digest,
                        },
                        code_path=__file__,
                        extras=extras,
                    )
                    # This exact group is retained once and passed unchanged to queued replay.
                    with db.cursor(row_factory=tuple_row) as cur:
                        time, url = cur.execute(
                            "SELECT captured_at,requested_uri FROM raw.fetch WHERE id=%s",
                            (captures[dataset],),
                        ).fetchone()
                    handoff = dict(
                        source_url=data_urls[dataset],
                        artifact_sha256=batch.artifact_sha,
                        captured_at=time.isoformat(),
                        fetch_id=str(captures[dataset]),
                        input_manifest_sha=input_sha,
                    )
                    continuation = continuations_for(spec, source_id)(handoff)
                    if len(continuation) != 1:
                        raise ValueError("Grouped data capture has no continuation")
                    source_continuations.extend(continuation)
                    if enqueue is not None:
                        enqueue(continuation[0], connection=db)
                    result = publish_batch(
                        db,
                        batch,
                        source_id=source_id,
                        fetch_id=captures[dataset],
                        input_manifest_sha=input_sha,
                    )
                    published[dataset] = dict(
                        result,
                        codelists=structures.get(dataset, 0),
                        toc=toc.get(dataset),
                    )
                    quoted = {
                        "rail_pa_total": {"source_values": 1328},
                        "rail_pa_quartal": {
                            "source_values": 5324,
                            "publisher_rows": 5742,
                        },
                        "sza0016": {"source_values": 50, "publisher_rows": 25},
                    }.get(dataset, {})
                    for counter, expected in quoted.items():
                        actual = batch.counters[counter]
                        if actual != expected:
                            source_drift.append(
                                {
                                    "dataset": dataset,
                                    "counter": counter,
                                    "quoted": expected,
                                    "actual": actual,
                                }
                            )
            manifest["continuations"].extend(source_continuations)
            manifest["datasets"].update(published)
            manifest["drift"].extend(source_drift)
        except SchemaDrift as exc:
            pause_source(db, source_id)
            manifest["ok"] = False
            manifest["failures"].append(
                {"source": spec["source_key"], "code": exc.code, "detail": str(exc)}
            )
        except RuntimeError as exc:
            manifest["ok"] = False
            manifest["failures"].append(
                {
                    "source": spec["source_key"],
                    "code": "COLLECTION_FAILED",
                    "detail": str(exc),
                }
            )
    return manifest
