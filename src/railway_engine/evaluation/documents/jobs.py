"""Register comparisons and publish rows/results under the runner's lease fence."""

from copy import deepcopy
from dataclasses import asdict
import io
import json
import os
from pathlib import Path

from psycopg.types.json import Jsonb

from railway_engine.documents.parse.contracts import inline_schema
from railway_engine.documents.parse.publication import (
    DocumentPublisher,
    canonical_json,
    stable_id,
)
from railway_engine.documents.parse.service import publication_role
from railway_engine.storage import Storage
from .runner import checkpoint


def register_processors(jobs):
    manifests = json.loads(Path(__file__).with_name("processors.json").read_text())
    for manifest in manifests:
        for key in ("payload_schema", "result_schema"):
            manifest[key] = inline_schema({"$ref": manifest[key]})
        manifest["backoff"] = {
            "base_s": manifest["backoff"]["initial_s"],
            "cap_s": manifest["backoff"]["maximum_s"],
        }
        manifest["test_ref"] = {
            "duplicate": manifest["test_ref"]["duplicate_effect"],
            "killed": manifest["test_ref"]["killed_at_publication"],
        }
        jobs.register(manifest)


def publish(ctx, manifest, report, *, raw_root, reader, deadline, cancel):
    """The caller has validated and frozen manifest, source bytes and actual outputs."""
    checkpoint(deadline, cancel)
    actor = {
        k: str(v) if v is not None else None for k, v in asdict(ctx.request).items()
    }
    entries = {p["gold"]["page_id"]: p for p in manifest["pages"]}
    outputs = []
    row_count = 0
    with ctx.jobs.publication(ctx.claim) as db:
        store = Storage(raw_root, db)
        first = manifest["pages"][0]["gold"]["artifact_sha256"]
        trace_source = reader.execute(
            "SELECT s.source_id FROM doc.document d JOIN core.edition e ON e.id=d.edition_id JOIN core.dataset s ON s.id=e.dataset_id WHERE d.artifact_sha=%s",
            (first,),
        ).fetchall()
        if len(trace_source) != 1:
            raise ValueError("comparison trace needs one registered source")
        for row in report["rows"]:
            checkpoint(deadline, cancel)
            pred = row["prediction"]
            if "draft" not in pred:
                continue
            entry = entries[row["page_id"]]
            draft, normalized = measurement_grid(pred, entry["gold"])
            draft["parse"]["job_id"] = str(ctx.claim.run["id"])
            # Same immutable edition, with a separately identified shadow per reader/page.
            source = reader.execute(
                "SELECT d.edition_id,e.dataset_id,s.source_id FROM doc.document d JOIN core.edition e ON e.id=d.edition_id JOIN core.dataset s ON s.id=e.dataset_id WHERE d.artifact_sha=%s",
                (entry["gold"]["artifact_sha256"],),
            ).fetchall()
            if len(source) != 1:
                raise ValueError(
                    "comparison source must resolve to one registered edition"
                )
            images = reader.execute(
                "SELECT * FROM doc.page WHERE reading_id=%s ORDER BY page_no",
                (entry["primary_reading_id"],),
            ).fetchall()
            if not images or any(
                p["image_sha_view"] is None or p["image_sha_thumb"] is None
                for p in images
            ):
                raise ValueError("registered page images required")
            image_result = dict(
                artifact_sha=draft["document_key"],
                renderer_version=images[0]["renderer_version"],
                pages=[
                    dict(
                        page_no=p["page_no"],
                        width_pt=float(p["width_pt"]),
                        height_pt=float(p["height_pt"]),
                        rotation=p["rotation"],
                        image_sha_thumb=p["image_sha_thumb"],
                        image_sha_view=p["image_sha_view"],
                    )
                    for p in images
                ],
            )
            import hashlib

            identity = hashlib.sha256(
                canonical_json(
                    dict(
                        manifest=manifest, reader=row["reader"], page_id=row["page_id"]
                    )
                )
            ).hexdigest()
            context = dict(
                edition_id=str(source[0]["edition_id"]),
                processor_key="doc.compare@1",
                processor_version="1",
                config_digest=identity,
                role="shadow",
                context=actor,
            )
            from railway_engine.documents.publication.lineage import (
                parse_inputs,
                input_entry,
            )

            parent = reader.execute(
                "SELECT input_manifest_sha FROM core.reading WHERE id=%s AND edition_id=%s AND role='primary' AND status='published'",
                (entry["primary_reading_id"], source[0]["edition_id"]),
            ).fetchone()
            if not parent or not parent["input_manifest_sha"]:
                raise ValueError(
                    "comparison primary reading requires registered inputs"
                )
            with publication_role(db, "doc_writer"):
                db.execute("SELECT raw.manifest_write_lock()")
                gold_sha = store.put(
                    io.BytesIO(canonical_json(manifest)),
                    dict(
                        source_id=str(source[0]["source_id"]),
                        run_id=str(ctx.claim.run["id"]),
                        artifact_class="upload",
                        durability="original",
                        retention_class="original",
                        media_type="application/json",
                    ),
                )["sha256"]
                inputs = parse_inputs(
                    draft,
                    image_result,
                    context,
                    settings=dict(
                        comparison_manifest_sha=gold_sha,
                        reader=row["reader"],
                        page_id=row["page_id"],
                    ),
                    code_path=__file__,
                )
                inputs["inputs"].append(
                    input_entry(gold_sha, "attachment", "sha256:" + gold_sha)
                )
                inputs["parent_manifests"] = [parent["input_manifest_sha"]]
                published = DocumentPublisher(
                    db, store, read_connection=reader
                ).publish_document(
                    draft,
                    image_result,
                    normalized,
                    context,
                    input_manifest=inputs,
                    family_update=dict(
                        families=["passages", "tables"],
                        pages=None,
                        expected_manifest_sha=None,
                    ),
                )
                rid = published["parse_run_id"]
                values = []
                for table in normalized["tables"]:
                    for c in table["cells"]:
                        values.append(
                            dict(
                                table_id=stable_id(rid, "table", table["table_id"]),
                                r=c["r"],
                                c=c["c"],
                                page_no=table["pages"][0],
                                reader=row["reader"],
                                text=c["text_raw"],
                                value_norm=c["value_num"],
                                unit=c["unit"],
                                bbox=c["bbox"],
                                bbox_norm=c["bbox_norm"],
                            )
                        )
                if values:
                    db.execute(
                        "SELECT doc.record_reader_cells(%s,%s,%s)",
                        (ctx.claim.run["id"], rid, Jsonb(values)),
                    )
            outputs.append(rid)
            row_count += len(values)
        checkpoint(deadline, cancel)
        report["reading_ids"] = outputs
        report["run_id"] = str(ctx.claim.run["id"])
        # Provenance is retained in a registered trace artifact; no hosted calls here.
        blob = canonical_json(report)
        artifact = store.put(
            io.BytesIO(blob),
            dict(
                source_id=str(trace_source[0]["source_id"]),
                artifact_class="trace_log",
                durability="unique_derived",
                retention_class="unique_derived",
                source_artifact_sha=None,
                run_id=str(ctx.claim.run["id"]),
                media_type="application/json",
            ),
        )
        result = dict(
            artifact_sha=artifact["sha256"],
            byte_count=len(blob),
            record_count=row_count,
            upstream_version="document-quality/1",
            reading_id=None,
            output_ids=outputs,
            counters=dict(
                labelled=report["labelled"],
                target=report["target"],
                paired=report["paired"],
                qualified=int(report["answer_path_qualified"]),
            ),
            failures=[
                dict(code="reader_failed", subject=r["page_id"], detail=r["failure"])
                for r in report["rows"]
                if r["failure"]
            ],
        )
        checkpoint(deadline, cancel)
        ctx.jobs.complete(ctx.claim, result, connection=db)
    return result


def compare_job(ctx, payload):
    from .cli import execute
    from .labels import load_json

    config = load_json(os.environ["RAIL_DOC_QUALITY_CONFIG"])
    return execute(config["manifest"], config["out"], ctx=ctx, payload=payload)[1]


def measurement_grid(prediction, gold):
    """Align separate measurement tables to geometry, retaining unmatched native cells."""
    from .metrics import match

    draft = deepcopy(prediction["draft"])
    native = [c for t in prediction["normalized"]["tables"] for c in t["cells"]]
    pairs = match(gold["cells"], native)
    page = next(p for p in draft["pages"] if p["page_no"] == gold["page_no"])
    tables = {}

    def missing(g):
        box = g["bbox_norm"]
        w, h = page["width_pt"], page["height_pt"]
        return dict(
            r=g["r"],
            c=g["c"],
            rowspan=1,
            colspan=1,
            text_raw="",
            text_norm="",
            is_header=False,
            bbox=[box[0] * w, box[1] * h, box[2] * w, box[3] * h],
            bbox_norm=box,
            row_path=[],
            col_path=[],
            value_kind="missing",
            value_num=None,
            unit=None,
            scale="1",
            unit_source="unknown",
            symbol_raw=None,
            missing_reason="not_observed",
            publisher_status=None,
            locale="und",
            footnote_refs=[],
            source="text_layer",
            strength="text_layer_unchecked",
            flags=["missing_prediction"],
        )

    for i, g in enumerate(gold["cells"]):
        cell = deepcopy(native[pairs[i]]) if i in pairs else missing(g)
        cell.update(r=g["r"], c=g["c"], rowspan=1, colspan=1)
        tables.setdefault("measurement:" + g["table_id"], []).append(cell)
    for j, c in enumerate(native):
        if j not in pairs.values():
            c = deepcopy(c)
            c.update(r=j, c=0, rowspan=1, colspan=1)
            tables.setdefault("measurement:unmatched-native", []).append(c)
    draft["blocks"] = [b for b in draft["blocks"] if b["kind"] != "table"]
    draft["tables"] = []
    for key, cells in tables.items():
        text = "\n".join(c["text_raw"] for c in cells)
        bid = "block:" + key
        draft["blocks"].append(
            dict(
                block_id=bid,
                kind="table",
                level=None,
                text=text,
                text_raw=text,
                lang="und",
                order=len(draft["blocks"]),
                heading_path=[],
                parent_block_id=None,
                regions=[
                    dict(
                        kind="pdf",
                        page_no=gold["page_no"],
                        bbox=[0, 0, page["width_pt"], page["height_pt"]],
                        bbox_norm=[0, 0, 1, 1],
                        coord="top_left",
                    )
                ],
                char_span=dict(start=0, end=len(text)),
                source_reader="structural",
                reader_version="measurement/1",
                strength="text_layer_unchecked",
                ocr_conf=None,
                flags=[],
                table_id=key,
                figure_id=None,
            )
        )
        draft["tables"].append(
            dict(
                table_id=key,
                block_id=bid,
                title=None,
                pages=[gold["page_no"]],
                cells=cells,
                checks=[],
                unit_source=None,
            )
        )
    cells = [c for t in draft["tables"] for c in t["cells"]]
    normalized = dict(
        tables=draft["tables"],
        cells=cells,
        evidence_selectors=[],
        checks=[],
        counts=dict(
            tables=len(tables),
            cells=len(cells),
            flags=sum(len(c["flags"]) for c in cells),
        ),
    )
    return draft, normalized


def claim_submitted(jobs, run_id):
    """Direct CLI uses the thin ledger; platform workers own pgqueuer delivery."""
    if jobs.backend != "thin-ledger":
        raise ValueError("use the registered worker for pgqueuer comparisons")
    with jobs.connection() as guard, guard.transaction():
        state = guard.execute(
            "SELECT status FROM ops.run WHERE id=%s", (run_id,)
        ).fetchone()
        if not state or state["status"] != "queued":
            return None
        # Keep unrelated queued comparisons out of this short claim. The public
        # claim port uses SKIP LOCKED; no lease or status of those runs changes.
        guard.execute(
            "SELECT id FROM ops.run WHERE lane='doc' AND queue_key='document-quality' AND status='queued' AND id<>%s FOR UPDATE",
            (run_id,),
        ).fetchall()
        return jobs.claim(
            "doc-quality-cli", lanes=["doc"], queue_keys=["document-quality"]
        )
