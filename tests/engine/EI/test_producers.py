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
