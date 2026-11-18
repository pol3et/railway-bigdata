"""Producers cannot publish numeric rows without explicitly supplied lineage."""

import inspect
import pytest


@pytest.mark.parametrize(
    "module,name",
    [
        ("railway_engine.acquisition.stats.service", "publish_batch"),
        ("railway_engine.acquisition.projects.publication", "publish_records"),
        ("railway_engine.acquisition.projects.publication", "publish_csv"),
    ],
)
def test_explicit_manifest_is_mandatory(module, name):
    import importlib

    function = getattr(importlib.import_module(module), name)
    # Missing lineage must fail at the port, before any DB or source operation.
    with pytest.raises(TypeError, match="input_manifest_sha"):
        if name == "publish_batch":
            function(None, None, source_id="source", fetch_id="fetch")
        elif name == "publish_csv":
            function(None, b"", "projects", "sha", "source", "fetch")
        else:
            function(
                None,
                [],
                source_id="source",
                sha="sha",
                fetch_id="fetch",
                dataset_key="x",
                semantic="x",
                source_rows=0,
                processor="x",
                config_digest="x",
            )


def test_queue_identity_preserves_legacy_and_hashes_generation_payload():
    from railway_engine.jobs.runner import payload_identity

    schema = {
        "oneOf": [
            {"type": "object", "required": ["reading_id"]},
            {
                "type": "object",
                "required": ["document_id"],
                "x-idempotency": "canonical/1",
            },
        ]
    }
    processor = dict(
        processor_key="doc.embed@1",
        idempotency_template="docemb:{reading_id}",
        payload_schema=schema,
    )
    assert payload_identity(processor, {"reading_id": "old"}) == "docemb:old"
    a = {"document_id": "doc", "passages_sha": "a" * 64, "tables_sha": None}
    assert payload_identity(processor, a) == payload_identity(
        processor, dict(reversed(list(a.items())))
    )
    assert payload_identity(processor, a) != payload_identity(
        processor, a | {"passages_sha": "b" * 64}
    )
    assert payload_identity(processor, a) != payload_identity(
        processor | {"processor_key": "doc.embed@2"}, a
    )


def test_migration_manifest_preserves_applied_prefix():
    import runpy
    from pathlib import Path
    import pytest

    root = Path(__file__).resolve().parents[3]
    checker = runpy.run_path(str(root / "contracts/check.py"))["check_migration_order"]
    import json

    manifest = json.loads((root / "contracts/migrations.json").read_text())
    prefix = json.loads((root / "contracts/migration-prefix.json").read_text())["migrations"]
    checker(manifest["migrations"], prefix)
    changed = json.loads(json.dumps(manifest))
    changed["migrations"][1], changed["migrations"][2] = (
        changed["migrations"][2],
        changed["migrations"][1],
    )
    with pytest.raises(ValueError, match="prefix"):
        checker(changed["migrations"], prefix)
    changed = json.loads(json.dumps(manifest))
    changed["migrations"][1]["file"] = "0001z_renumbered.sql"
    with pytest.raises(ValueError, match="prefix"):
        checker(changed["migrations"], prefix)


def test_statistics_continuation_refuses_absent_grouped_inputs():
    import pytest
    from railway_engine.acquisition.stats import source_specs
    from railway_engine.acquisition.stats.adapter import continuations_for

    spec = source_specs()[0]
    handoff = dict(
        source_url=spec["base_url"] + "/sdmx/2.1/data/rail_pa_total",
        artifact_sha256="a" * 64,
        captured_at="2026-11-15T10:00:00Z",
    )
    with pytest.raises(ValueError, match="GROUPED_INPUT_MANIFEST_REQUIRED"):
        continuations_for(spec, "00000000-0000-4000-8000-000000000001")(handoff)


def test_grouped_statistics_requires_structure_and_codes(inputs, db):
    from railway_engine.acquisition.stats.jobs import require_grouped_inputs
    from railway_engine.jobs.worker import JobError
    import pytest

    sha = inputs.register()
    with pytest.raises(JobError, match="GROUPED_METADATA_REQUIRED"):
        require_grouped_inputs(
            db,
            inputs.store,
            dict(
                input_manifest_sha=sha,
                artifact_sha=inputs.data,
                parser_id="rail_pa_total",
                # The legacy v1 payload requires both structure and code inputs.
                parser_version="1",
            ),
        )
