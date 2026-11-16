import json
import subprocess
import sys
from pathlib import Path

from .test_publication import publish_html, database  # noqa: F401

ROOT = Path(__file__).resolve().parents[3]


def test_component_cli_queues_canonical_claims(harness, tmp_path, capsys, monkeypatch):
    from railway_engine.documents.news.cli import main

    published, handoff, _ = publish_html(harness)
    manifest = tmp_path / "documents.json"
    manifest.write_text(json.dumps({"documents": [handoff]}))
    monkeypatch.setenv("RAIL_JOB_DATABASE_URL", harness["database"])
    monkeypatch.setenv("RAIL_ADMIN_RO_DATABASE_URL", harness["database"])
    monkeypatch.setenv("RAIL_DATABASE_URL", harness["database"])
    monkeypatch.setenv("RAIL_RAW_ROOT", str(harness["storage"].root))
    assert (
        main(
            [
                "claims",
                "--manifest",
                str(manifest),
                "--model",
                "synthetic",
                "--prompt-version",
                "N-test/1",
            ]
        )
        == 0
    )
    value = json.loads(capsys.readouterr().out)
    assert value["queued"] == 1 and value["missing"] == []
    row = (
        harness["db"]
        .execute(
            "SELECT payload FROM ops.run WHERE queue_key='batch.doc.claim_extract'"
        )
        .fetchone()[0]
    )
    assert (
        row["reading_id"] == published["parse_run_id"] and len(row["passage_ids"]) <= 10
    )
    assert set(row) == {
        "reading_id",
        "passage_ids",
        "role",
        "model",
        "prompt_version",
        "input_digest",
        "source_generations",
    }
    assert harness["calls"] == []


def test_missing_manifest_and_loader_help_are_explicit(tmp_path):
    from railway_engine.documents.news.cli import main

    assert (
        main(
            [
                "claims",
                "--manifest",
                str(tmp_path / "missing.json"),
                "--model",
                "synthetic",
                "--prompt-version",
                "N-test/1",
            ]
        )
        == 2
    )
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "railway_engine",
            "component",
            "documents.news",
            "--help",
        ],
        cwd=ROOT,
        capture_output=True,
        check=False,
        text=True,
    )
    assert result.returncode == 0 and "claims" in result.stdout


def test_processor_manifest_matches_c():
    from jsonschema import Draft202012Validator

    from railway_engine.documents.parse.contracts import registry

    manifest = json.loads(
        (ROOT / "src/railway_engine/documents/news/processors.json").read_text()
    )
    schema = json.loads((ROOT / "contracts/jobs/processor.schema.json").read_text())
    for value in manifest:
        Draft202012Validator(schema, registry=registry()).validate(value)
