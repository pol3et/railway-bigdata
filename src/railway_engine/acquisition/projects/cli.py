"""Component CLI for bounded checkpoint acquisition (P owns top-level aliases)."""

import argparse
import hashlib
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import psycopg
import yaml
from psycopg.rows import dict_row

from railway_engine.acquisition.gateway import FetchGateway
from railway_engine.storage import Storage

from . import capture, feeds, notices, publication, seeds
from .contracts import ROOT
from .portfolio import PARSER_VERSION, parse_csv, rows, semantic_hash


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="railway-engine component acquisition.projects"
    )
    parser.add_argument("--raw-root", default=os.environ.get("RAIL_RAW_ROOT"))
    parser.add_argument("--output", required=True, help="small JSON evidence manifest")
    sub = parser.add_subparsers(dest="action", required=True)
    fetch = sub.add_parser("fetch")
    fetch.add_argument("--seed", default=str(ROOT / "config/sources/documents.yaml"))
    collect = sub.add_parser("collect")
    collect.add_argument("--slice", choices=["checkpoint-projects"], required=True)
    collect.add_argument(
        "--capture-only",
        action="store_true",
        help="capture and validate all rows; do not claim canonical publication",
    )
    replay = sub.add_parser(
        "reprocess-held",
        help="publish corrected readings from held CINEA bytes; offline",
    )
    replay.add_argument("--parser-version", choices=["2"], required=True)
    args = parser.parse_args(argv)
    if not args.raw_root:
        parser.error("RAIL_RAW_ROOT required")
    url = os.environ.get("RAIL_DATABASE_URL")
    if not url:
        parser.error("RAIL_DATABASE_URL required")
    root = Path(args.raw_root).expanduser()
    root.mkdir(parents=True, exist_ok=True)
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    results = []

    def observe(row):
        results.append(row)
        output.write_text(
            json.dumps(
                {"captured_at": datetime.now(UTC).isoformat(), "items": results},
                indent=2,
                default=str,
            )
            + "\n"
        )
        print(
            json.dumps(
                {k: row[k] for k in ("id", "status", "reason", "sha256") if k in row}
            ),
            flush=True,
        )

    with psycopg.connect(url, autocommit=True, row_factory=dict_row) as db:
        if args.action == "reprocess-held":
            store = Storage(root, db)
            actor = {
                "workspace_id": str(
                    store.scalar("SELECT id FROM app.workspace WHERE slug='system'")
                ),
                "user_id": None,
            }
            held = db.execute("""SELECT DISTINCT ON (f.source_id,f.request_key,f.artifact_sha)
                f.id,f.source_id,f.request_key,f.artifact_sha FROM raw.fetch f
                JOIN core.dataset d ON d.source_id=f.source_id AND d.publisher_code='cinea:'||f.request_key
                WHERE f.outcome<>'failed' AND f.request_key IN ('projects','beneficiaries','locations')
                ORDER BY f.source_id,f.request_key,f.artifact_sha,f.captured_at DESC,f.id DESC""").fetchall()
            for row in held:
                entry = {
                    "id": str(row["id"]),
                    "sha256": row["artifact_sha"],
                    "status": "unavailable",
                }
                try:
                    with store.open(
                        row["artifact_sha"],
                        {"purpose": "reprocess_held", "actor_context": actor},
                    ) as stream:
                        data = stream.read()
                    entry["publication"] = publication.publish_csv(
                        db,
                        data,
                        row["request_key"],
                        row["artifact_sha"],
                        str(row["source_id"]),
                        str(row["id"]),
                        parser_version=args.parser_version,
                        input_manifest_sha=_inputs(
                            db,
                            store,
                            row["source_id"],
                            row["artifact_sha"],
                            "acq.projects_parse@1",
                            args.parser_version,
                            {"kind": row["request_key"]},
                        ),
                    )
                    entry["status"] = "published"
                except Exception as exc:  # Per-capture boundary; never echo bytes or connection details.
                    entry["reason"] = getattr(exc, "code", type(exc).__name__)
                observe(entry)
            if not held:
                output.write_text(json.dumps({"items": []}) + "\n")
            return 0 if all(r["status"] == "published" for r in results) else 1
        # Processor manifests are installed by the deployment role, never acq_writer.
        gateway = FetchGateway(Storage(root, db), timeout=30)
        if args.action == "fetch":
            documents = seeds.load(args.seed)

            def source_for(item):
                return publication.register_source(
                    db,
                    "document:" + item["id"],
                    item["publisher"],
                    "news" if item["kind"] == "press" else "document",
                    item["url"],
                )

            capture.fetch_documents(
                gateway, documents, source_for=source_for, observer=observe
            )
        else:
            spec = yaml.safe_load((ROOT / "config/sources/projects.yaml").read_text())
            source = publication.register_source(
                db, spec["source_key"], spec["publisher"], "registry"
            )
            for item in spec["items"]:
                entry = {"id": item["id"], "url": item["url"], "status": "unavailable"}
                try:
                    outcome = gateway.fetch(
                        seeds.item_ref(item), source_id=source, trigger="manual"
                    )
                    entry["outcome"] = outcome
                    sha = outcome.get("artifact_sha")
                    if sha:
                        with gateway.store.open(
                            sha,
                            {
                                "purpose": "projects_parse",
                                "actor_context": {
                                    "workspace_id": str(
                                        gateway.store.scalar(
                                            "SELECT id FROM app.workspace WHERE slug='system'"
                                        )
                                    ),
                                    "user_id": None,
                                },
                            },
                        ) as f:
                            data = f.read()
                        counts = {}
                        for record in parse_csv(data, item["id"], sha, source):
                            counts[record.table] = counts.get(record.table, 0) + 1
                        entry.update(
                            sha256=sha,
                            byte_count=len(data),
                            source_rows=sum(1 for _ in rows(data, item["id"])),
                            semantic_hash=semantic_hash(data, item["id"]),
                            record_counts=counts,
                            status="validated_capture",
                        )
                        if not args.capture_only:
                            details = capture._capture_details(
                                gateway, source, sha, outcome.get("fetch_id")
                            )
                            entry["publication"] = publication.publish_csv(
                                db,
                                data,
                                item["id"],
                                sha,
                                source,
                                str(details["id"]),
                                input_manifest_sha=_inputs(
                                    db,
                                    gateway.store,
                                    source,
                                    sha,
                                    "acq.projects_parse@1",
                                    PARSER_VERSION,
                                    {"kind": item["id"]},
                                ),
                            )
                            entry["status"] = "published"
                    else:
                        entry["reason"] = outcome.get("error_code") or outcome["kind"]
                except Exception as exc:  # noqa: BLE001 - per-source boundary records sanitized failure metadata
                    entry.update(
                        status="unavailable",
                        reason=getattr(exc, "code", type(exc).__name__),
                    )
                observe(entry)
            # Thin slices are bounded and use the same capture gateway.
            from datetime import timedelta
            from types import SimpleNamespace

            from .adapter import NoticeAdapter

            ted = publication.register_source(db, "ted_koralm", "TED", "registry")
            adapter = NoticeAdapter(ted)
            actor = {
                "workspace_id": str(
                    gateway.store.scalar(
                        "SELECT id FROM app.workspace WHERE slug='system'"
                    )
                ),
                "user_id": None,
            }
            try:
                refs = list(
                    adapter.discover(
                        SimpleNamespace(
                            http=gateway, store=gateway.store, actor_context=actor
                        ),
                        spec["procurement"],
                        None,
                    )
                )
                observe(
                    {
                        "id": "ted-search",
                        "status": adapter.coverage["status"],
                        "coverage": adapter.coverage,
                    }
                )
                for ref in refs:
                    try:
                        outcome = gateway.fetch(
                            ref,
                            source_id=ted,
                            trigger="manual",
                            artifact_class="notice",
                        )
                        entry = {
                            "id": "ted:" + ref["item_key"],
                            "outcome": outcome,
                            "status": "unavailable",
                        }
                        if outcome.get("artifact_sha"):
                            with gateway.store.open(
                                outcome["artifact_sha"],
                                {"purpose": "notice_parse", "actor_context": actor},
                            ) as f:
                                data = f.read()
                            records = list(
                                notices.parse_notice(data, outcome["artifact_sha"], ted)
                            )
                            entry.update(
                                status="validated_capture"
                                if records
                                else "outside_scope",
                                record_count=len(records),
                                sha256=outcome["artifact_sha"],
                            )
                            if records and not args.capture_only:
                                details = capture._capture_details(
                                    gateway,
                                    ted,
                                    outcome["artifact_sha"],
                                    outcome.get("fetch_id"),
                                )
                                entry["publication"] = publication.publish_records(
                                    db,
                                    records,
                                    source_id=ted,
                                    sha=outcome["artifact_sha"],
                                    fetch_id=str(details["id"]),
                                    dataset_key="ted:koralm",
                                    semantic=hashlib.sha256(data).hexdigest(),
                                    source_rows=1,
                                    processor="acq.notice_parse@1",
                                    config_digest=hashlib.sha256(
                                        b"eforms@1"
                                    ).hexdigest(),
                                    input_manifest_sha=_inputs(
                                        db,
                                        gateway.store,
                                        ted,
                                        outcome["artifact_sha"],
                                        "acq.notice_parse@1",
                                        "1",
                                        {"parser": "eforms@1"},
                                    ),
                                )
                                entry["status"] = "published"
                        notices.notice_finished(
                            adapter.coverage,
                            ref["item_key"],
                            "parsed" if outcome.get("artifact_sha") else "failed",
                        )
                        entry["coverage_counters"] = notices.coverage_counters(
                            adapter.coverage
                        )
                        observe(entry)
                    except Exception as exc:
                        notices.notice_finished(
                            adapter.coverage,
                            ref["item_key"],
                            "unsupported_format"
                            if isinstance(exc, notices.UnsupportedNotice)
                            else "failed",
                        )
                        observe(
                            {
                                "id": "ted:" + ref["item_key"],
                                "status": "unavailable",
                                "reason": getattr(exc, "code", type(exc).__name__),
                                "coverage_counters": notices.coverage_counters(
                                    adapter.coverage
                                ),
                            }
                        )
                observe(
                    {
                        "id": "ted-coverage",
                        "coverage": adapter.coverage,
                        "counters": notices.coverage_counters(adapter.coverage),
                    }
                )
            except Exception as exc:  # noqa: BLE001 - per-source boundary records sanitized failure metadata
                observe(
                    {
                        "id": "ted-search",
                        "status": "unavailable",
                        "reason": getattr(exc, "code", type(exc).__name__),
                        "coverage": adapter.coverage,
                    }
                )
            feed_spec = yaml.safe_load((ROOT / "config/sources/feeds.yaml").read_text())
            end = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
            window = {
                "from": (end - timedelta(days=7)).isoformat().replace("+00:00", "Z"),
                "to": end.isoformat().replace("+00:00", "Z"),
            }
            for feed in feed_spec["feeds"]:
                entry = {"id": feed["id"], "status": "unavailable", "window": window}
                try:
                    source = publication.register_source(
                        db, "feed:" + feed["id"], "Public feed", "news", feed["url"]
                    )
                    outcome = gateway.fetch(
                        seeds.item_ref(dict(feed, expected_media="application/xml")),
                        source_id=source,
                        trigger="manual",
                    )
                    if outcome.get("artifact_sha"):
                        with gateway.store.open(
                            outcome["artifact_sha"],
                            {"purpose": "feed", "actor_context": actor},
                        ) as f:
                            data = f.read()
                        links = feeds.candidates(
                            data,
                            feed_url=feed["url"],
                            keywords=feed_spec["keywords"],
                            window=window,
                            rail_specific=feed["rail_specific"],
                        )
                        for link in links:
                            link["found_in_artifact_sha"] = outcome["artifact_sha"]
                        with db.transaction():
                            publication.register_links(db, links)
                        entry.update(
                            status="stored",
                            sha256=outcome["artifact_sha"],
                            candidates=len(links),
                        )
                    else:
                        entry["reason"] = outcome.get("error_code") or outcome["kind"]
                except Exception as exc:  # noqa: BLE001 - per-source boundary records sanitized failure metadata
                    entry["reason"] = getattr(exc, "code", type(exc).__name__)
                observe(entry)
    return 0 if all(r["status"] != "unavailable" for r in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())


def _inputs(db, store, source, sha, processor, version, settings):
    from railway_engine.documents.publication.lineage import register_capture_inputs

    return register_capture_inputs(
        db,
        store,
        source_id=source,
        sha=sha,
        processor_key=processor,
        processor_version=version,
        settings=settings,
        code_path=__file__,
    )
