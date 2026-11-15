from types import SimpleNamespace

import pytest

from railway_engine.calculations import CalculationError
from railway_engine.tools.evidence.snapshot import merge_identities, require_result


def test_candidate_union_preserves_each_family_and_composite_identity():
    target = {"readings": ["a"], "representations": {"evidence": ["e1"], "embeddings": []}}
    merge_identities(target, {"readings": ["a", "b"], "representations": {
        "evidence": ["e2"], "embeddings": [{"chunk_id": "c", "model": "m", "model_revision": "1"},
        {"chunk_id": "c", "model": "m", "model_revision": "2"}]}})
    assert target["readings"] == ["a", "b"]
    assert target["representations"]["evidence"] == ["e1", "e2"]
    assert len(target["representations"]["embeddings"]) == 2


def test_equal_digest_does_not_authorize_another_task():
    manifest = dict(evidence_manifest_sha="a", selected_results=[])
    stored = dict(id="r", evidence_manifest_sha="a", agent_run_id="other", render_tables={"task_id": "t"})
    with pytest.raises(CalculationError):
        require_result(manifest, stored, dict(task_id="t", agent_run_id="run"), "h")


def test_selected_prior_result_requires_exact_result_and_digest():
    manifest = dict(evidence_manifest_sha="a", selected_results=[dict(result_id="old", manifest_sha="b")])
    stored = dict(id="old", evidence_manifest_sha="b", render_tables={})
    require_result(manifest, stored, {}, "h")
    with pytest.raises(CalculationError):
        require_result(manifest, stored | {"id": "unselected"}, {}, "h")


def test_direct_derivation_preserves_sha_and_mixed_sources_refuse(monkeypatch):
    from railway_engine.widgets.versions import service
    source = SimpleNamespace(descriptor={"handle": "one"}, source=None, citations={}, record_values={})
    second = SimpleNamespace(descriptor={"handle": "two"}, source=None, citations={}, record_values={})
    monkeypatch.setattr(service, "source_metadata", lambda s: {})
    monkeypatch.setattr(service, "read_complete", lambda store, ctx, h:
        dict(evidence_manifest_sha="a" if h == "one" else "b", render_tables={"manifest_handle": "manifest-"+h}))
    obj = SimpleNamespace(store=None, manifest=None)
    execution = dict(executor_version="test", columns=[], table=[], coverage=[], diagnostics=[], row_lineage={})
    payload = service.WidgetVersions._result_payload(obj, {}, {}, execution, {"source": source}, "widget")
    assert payload["evidence_manifest_sha"] == "a"
    assert payload["render_tables"]["manifest_handle"] == "manifest-one"
    with pytest.raises(CalculationError):
        service.WidgetVersions._result_payload(obj, {}, {}, execution, {"source": source, "two": second}, "widget")
