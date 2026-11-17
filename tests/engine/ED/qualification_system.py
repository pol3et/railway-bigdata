"""Run frozen qualification and separate controls; synthetic runs never release.

The config contains selection_path, requirements_path, truth_paths and frozen
reader_revisions. Missing human returns produce only a blocked receipt.
"""

import argparse
import json
import os
from contextlib import nullcontext
from pathlib import Path
from time import monotonic

from railway_engine.evaluation.documents.labels import load_json
from railway_engine.evaluation.documents.preparation import (
    coverage_receipt,
    freeze_manifest,
)
from railway_engine.evaluation.documents.reporting import (
    native_control,
    summarize,
    verify_terminal,
)


def run(
    config,
    out,
    *,
    connection=None,
    execute_comparison=None,
    measure_prose=None,
    read_scan=None,
):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)

    def write(name, data):
        (out / name).write_text(
            json.dumps(data, ensure_ascii=False, indent=2, default=str) + "\n"
        )

    synthetic = config.get("synthetic") is True
    try:
        import psycopg

        selection = load_json(config["selection_path"])
        requirements = load_json(config["requirements_path"])
        paths = config["truth_paths"]
        if not all(
            Path(paths[k]).exists() for k in ("bundle_path", "return_path", "pages_dir")
        ):
            raise ValueError("human returns required")
        with (
            nullcontext(connection)
            if connection is not None
            else psycopg.connect(os.environ["RAIL_ADMIN_RO_DATABASE_URL"]) as db
        ):
            manifest = freeze_manifest(
                selection,
                requirements,
                paths,
                connection=db,
                reader_revisions=config["reader_revisions"],
            )
        coverage = coverage_receipt(
            selection, manifest, requirements, synthetic=synthetic
        )
        write("coverage.json", coverage)
        write("manifest.json", manifest)
        deadline = monotonic() + manifest["settings"]["run_timeout_s"]
        if execute_comparison is None:
            from railway_engine.evaluation.documents.cli import execute

            execute_comparison = execute
        code, publication = execute_comparison(out / "manifest.json", out)
        native = [
            native_control(e, sampled=coverage.get("measurement_mode") == "railway-snippets/1")
            for e in manifest["pages"]
            if e["media_type"] == "application/warc"
        ]
        write("controls.json", {"native": native})
        if measure_prose is None:

            def measure_prose(questions, corpus):
                from railway_engine.documents.search.embeddings import LocalEmbedder
                from railway_engine.documents.search.service import SearchService
                from railway_engine.evaluation.documents.retrieval import (
                    measure,
                    score_retrieval,
                )

                with psycopg.connect(
                    os.environ["RAIL_ADMIN_RO_DATABASE_URL"], autocommit=True
                ) as db:
                    service = SearchService(
                        db, embedder=LocalEmbedder(os.environ["RAIL_MODEL_CACHE_ROOT"])
                    )
                    return score_retrieval(
                        questions,
                        measure(
                            service,
                            questions,
                            corpus,
                            deadline=deadline,
                            cancel=lambda: False,
                        ),
                    )

        prose = (
            measure_prose(
                requirements.get("passage_questions", []),
                manifest["corpus_reading_ids"],
            )
            if requirements.get("passage_questions")
            else {"questions": []}
        )
        write("prose-retrieval.json", prose)
        scan = next(
            (e for e in manifest["pages"] if e["gold"]["page_kind"] == "scan"), None
        )
        ocr = {"attempted": False, "strength": "ocr_read", "failure": "not configured"}
        if scan:
            try:
                if read_scan is None:
                    from railway_engine.documents.tables.scan import ScanReader
                    from railway_engine.evaluation.documents.runner import checkpoint
                    from railway_engine.storage import Storage

                    checkpoint(deadline, lambda: False)
                    with psycopg.connect(os.environ["RAIL_DATABASE_URL"]) as db:
                        # Select the retained root of this original; no second copy.
                        storage = Storage(Path(scan["source_path"]).parents[3], db)
                        reader = ScanReader(
                            storage,
                            actor_context={
                                "workspace_id": os.environ["RAIL_WORKSPACE_ID"],
                                "user_id": os.environ.get("RAIL_USER_ID"),
                            },
                            run_id=config["ocr_run_id"],
                        )
                        value = reader.read_scan_page(
                            scan["gold"]["artifact_sha256"],
                            scan["gold"]["page_no"],
                            config["ocr_config"],
                        )
                else:
                    value = read_scan(scan)
                ocr = dict(value, attempted=True, strength="ocr_read")
            except Exception as exc:  # noqa: BLE001 - retain the independently measured OCR failure
                ocr = {
                    "attempted": True,
                    "strength": "ocr_read",
                    "failure": type(exc).__name__,
                }
        write("controls.json", {"native": native, "ocr": ocr})
        if not synthetic:
            # Both checks run after all inference, with fresh connection state.
            with psycopg.connect(os.environ["RAIL_ADMIN_RO_DATABASE_URL"]) as fresh:
                terminal = verify_terminal(fresh, publication)
                active = sorted(
                    str(r[0])
                    for r in fresh.execute(
                        "SELECT id FROM agent_v.document_readings()"
                    ).fetchall()
                )
                if active != sorted(manifest["corpus_reading_ids"]):
                    raise ValueError("corpus moved after comparison")
        else:
            terminal = dict(publication or {}, terminal_verified=False, synthetic=True)
        gate = load_json(out / "gate.json")
        gate["publication"] = terminal
        write("gate.json", gate)
        receipt = summarize(out, coverage, native, ocr, prose)
        receipt.update(
            status="synthetic" if synthetic else "measured", synthetic=synthetic
        )
        write("receipt.json", receipt)
        return 0 if receipt["release_qualified"] else 2 if code in (0, 2) else 3
    except Exception as exc:  # noqa: BLE001 - terminal driver boundary writes a fail-closed receipt
        write(
            "receipt.json",
            {
                "status": "blocked",
                "failure": type(exc).__name__,
                "synthetic": synthetic,
                "measurement_complete": False,
                "release_qualified": False,
            },
        )
        return 3


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    config = args.data / "system-config.json"
    return run(load_json(config) if config.exists() else {}, args.out)


if __name__ == "__main__":
    raise SystemExit(main())
