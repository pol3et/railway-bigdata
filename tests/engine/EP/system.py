"""Synthetic Docker publication proof. No hosted models or corpus-quality claim."""

import argparse
from copy import deepcopy
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "src"))

import psycopg
from infra.containers.test_support import migrated_test_database
from railway_engine.documents.publication.families import FamilyPublisher
from railway_engine.documents.publication.indexing import GenerationIndexer
from railway_engine.documents.publication.lineage import parse_inputs
from railway_engine.documents.search import SearchService
from railway_engine.documents.tables import normalize_tables
from railway_engine.storage import Storage
from railway_engine.tools.evidence.snapshot import freeze, load
from tests.engine.EP.test_families import FixedEmbedder
from tests.engine.EP.test_snapshot import context


def dump(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, default=str) + "\n")


def reparse(output):
    e = runpy.run_path(str(ROOT / "tests/engine/E/conftest.py"))
    q = runpy.run_path(str(ROOT / "tests/engine/Q/conftest.py"))
    pdf = e["pdf_bytes"].__wrapped__()
    handoff = e["handoff"].__wrapped__(pdf)
    hints = e["hints"].__wrapped__()
    policy = e["policy"].__wrapped__()
    parser = e["parser"].__wrapped__(pdf, handoff)
    parent = Path(
        os.environ.get(
            "RAIL_RAW_ROOT", str(Path.home() / "t9/<user>/data/RAILWAY/b-evpub/system")
        )
    )
    parent.mkdir(parents=True, exist_ok=True)
    with (
        migrated_test_database(
            None, "postgresql://postgres@127.0.0.1:55430/postgres"
        ) as url,
        TemporaryDirectory(dir=parent, prefix="system-") as root,
    ):
        with psycopg.connect(url) as db:
            publisher, draft, images, _, reading_context, storage = e[
                "publication"
            ].__wrapped__(db, url, parser, handoff, hints, policy, pdf, Path(root))
            # A deliberately incorrect synthetic table reading, then its correction.
            block = deepcopy(
                next(b for b in draft["blocks"] if b["regions"][0]["page_no"] == 2)
            )
            block.update(
                block_id="synthetic-table",
                kind="table",
                text="123.44",
                text_raw="123.44",
                order=len(draft["blocks"]),
                table_id="synthetic-table",
                strength="text_layer_unchecked",
            )
            block["char_span"] = dict(start=0, end=6)
            draft["blocks"].append(block)
            draft["tables"] = [
                dict(
                    table_id="synthetic-table",
                    block_id="synthetic-table",
                    title="EUR",
                    pages=[2],
                    cells=[q["cell"](0, 0, "123.44")],
                    checks=[],
                    unit_source=None,
                )
            ]
            config = dict(
                embedding_model=FixedEmbedder.model,
                model_revision=FixedEmbedder.revision,
                keyword_engine="builtin",
            )

            def publish(value, version, families, head, pages=None):
                rc = dict(reading_context, config_digest=version * 64)
                normalized = normalize_tables(
                    value,
                    dict(
                        publisher_family="generic",
                        locale="en",
                        symbol_policy_version="1",
                    ),
                )
                inputs = parse_inputs(
                    value,
                    images,
                    rc,
                    settings={"synthetic_stage": version},
                    code_path=__file__,
                )
                result = publisher.publish_document(
                    value,
                    images,
                    normalized,
                    rc,
                    input_manifest=inputs,
                    family_update=dict(
                        families=families, pages=pages, expected_manifest_sha=head
                    ),
                )
                document, head = db.execute(
                    "SELECT id,generation_manifest_sha FROM doc.document WHERE edition_id=%s",
                    (rc["edition_id"],),
                ).fetchone()
                return result, str(document), head, inputs

            result, document, head, inputs = publish(
                draft, "a", ["passages", "tables"], None
            )
            families = FamilyPublisher(db, storage)
            before = families.load(head)
            indexed = GenerationIndexer(
                db, storage, embedder=FixedEmbedder()
            ).index_generation(
                document,
                before["families"]["passages"],
                before["families"]["tables"],
                config,
            )
            head = db.execute(
                "SELECT generation_manifest_sha FROM doc.document WHERE id=%s",
                (document,),
            ).fetchone()[0]
            before = families.load(head)
            c = context(db)
            db.commit()
            handle = freeze(
                db, c, expires_at=(datetime.now(UTC) + timedelta(minutes=2)).isoformat()
            )
            old = load(db, c, handle)
            pid = str(
                db.execute(
                    "SELECT id FROM doc.passage WHERE reading_id=%s AND page_no=2 AND kind='paragraph' ORDER BY ordinal LIMIT 1",
                    (result["parse_run_id"],),
                ).fetchone()[0]
            )
            quote_before = SearchService.for_task(
                db, c, old["evidence_manifest_sha"], embedder=FixedEmbedder()
            ).read_passage(pid)
            db.commit()
            corrected = deepcopy(draft)
            corrected["tables"][0]["cells"][0]["text_raw"] = "123.45"
            _, _, table_head, table_inputs = publish(
                corrected, "b", ["tables"], head, [2]
            )
            table_manifest = families.load(table_head)
            assert (
                table_manifest["families"]["passages"] == before["families"]["passages"]
            )
            assert table_manifest["families"]["chunks_embeddings"] is None
            table_index=GenerationIndexer(db,storage,embedder=FixedEmbedder()).index_generation(document,
                table_manifest["families"]["passages"],table_manifest["families"]["tables"],config)
            table_head=db.execute("SELECT generation_manifest_sha FROM doc.document WHERE id=%s",(document,)).fetchone()[0]
            table_manifest=families.load(table_head)
            db.commit()
            table_context=context(db);db.commit()
            table_task=load(db,table_context,freeze(db,table_context,expires_at=(datetime.now(UTC)+timedelta(minutes=2)).isoformat()))
            anchors={str(r[0]) for r in db.execute("SELECT passage_id FROM doc.doc_table WHERE id=ANY(%s::uuid[])",(table_task["representations"]["tables"],))}
            assert anchors <= set(table_task["representations"]["passages"])
            assert table_manifest["families"]["passages"]==before["families"]["passages"]
            db.commit()
            # Explicit OCR update includes passages and tables; old rows remain immutable.
            ocr = deepcopy(corrected)
            target = next(
                b
                for b in ocr["blocks"]
                if b["kind"] == "paragraph" and b["regions"][0]["page_no"] == 2
            )
            target.update(
                text=target["text"] + " Synthetic OCR correction.", strength="ocr_read"
            )
            target["char_span"]["end"] = target["char_span"]["start"] + len(
                target["text"]
            )
            _, _, ocr_head, ocr_inputs = publish(
                ocr, "c", ["passages", "tables"], table_head, [2]
            )
            after = families.load(ocr_head)
            indexed_after = GenerationIndexer(
                db, storage, embedder=FixedEmbedder()
            ).index_generation(
                document,
                after["families"]["passages"],
                after["families"]["tables"],
                config,
            )
            after_head = db.execute(
                "SELECT generation_manifest_sha FROM doc.document WHERE id=%s",
                (document,),
            ).fetchone()[0]
            after = families.load(after_head)
            db.commit()
            new_c = context(db)
            db.commit()
            new_handle = freeze(
                db,
                new_c,
                expires_at=(datetime.now(UTC) + timedelta(minutes=2)).isoformat(),
            )
            new = load(db, new_c, new_handle)
            quote_after = SearchService.for_task(
                db, c, old["evidence_manifest_sha"], embedder=FixedEmbedder()
            ).read_passage(pid)
            assert quote_after == quote_before
            assert pid not in new["representations"]["passages"]
            db.commit()
            cleanup = {
                ret: storage.cleanup(
                    dict(
                        retention_class=ret,
                        dry_run=True,
                        force=True,
                        reason="Synthetic system cleanup",
                        actor_context=handoff["context"],
                    )
                )
                for ret in ("original", "unique_derived", "regenerable")
            }
            db.commit()
            checks = dict(
                original_quote_unchanged=quote_before == quote_after,
                table_only_preserved_passages=True,
                new_task_excludes_replaced_passage=True,
                table_only_index=bool(table_index["chunks"]),
                table_anchor_closure=anchors <= set(table_task["representations"]["passages"]),
                composed_index=bool(indexed_after["chunks"]),
                cleanup_no_failures=not any(r["failures"] for r in cleanup.values()),
            )
            required = db.execute(
                "SELECT sha256 FROM raw.artifact WHERE raw.storage_required(sha256)"
            ).fetchall()
            protected = {s for result in cleanup.values() for s in result["protected"]}
            checks["every_required_input_protected"] = all(
                s[0] in protected for s in required
            )
            db.commit()
        with psycopg.connect(url) as reopened:
            reopened_quote = SearchService.for_task(
                reopened, c, old["evidence_manifest_sha"], embedder=FixedEmbedder()
            ).read_passage(pid)
            checks["reopened_quote_identical"] = reopened_quote == quote_before
        dump(
            output / "inputs.json",
            dict(initial=inputs, table=table_inputs, ocr=ocr_inputs),
        )
        dump(output / "generations-before.json", before)
        dump(output / "generations-after.json", dict(table=table_manifest, ocr=after))
        dump(output / "task-manifests.json", dict(old=old, table=table_task, new=new))
        dump(output / "quote-before.json", quote_before)
        dump(output / "quote-after.json", reopened_quote)
        dump(output / "cleanup.json", cleanup)
        dump(output / "checks.json", checks)
        if not all(checks.values()):
            raise AssertionError(checks)
        print(json.dumps(checks, sort_keys=True))


def faults(output):
    command = [
        sys.executable,
        "-m",
        "pytest",
        "tests/engine/EI",
        "db/tests/EI",
        "db/tests/EP",
        "tests/engine/EP/test_families.py",
        "-v",
        "--import-mode=importlib",
        "-p",
        "no:cacheprovider",
    ]
    result = subprocess.run(command, cwd=ROOT, capture_output=True, text=True)
    (output / "pytest.txt").write_text(result.stdout + result.stderr)
    checks = dict(fault_suite_passed=result.returncode == 0, hosted_calls=0)
    dump(output / "checks.json", checks)
    print(result.stdout[-1800:])
    print(json.dumps(checks))
    if result.returncode:
        raise SystemExit(result.returncode)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=["reparse", "faults"], required=True)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    (reparse if args.case == "reparse" else faults)(args.output)


if __name__ == "__main__":
    main()
