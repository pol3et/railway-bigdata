"""All advertised presets must commit, replay and undo through the real tools."""
from copy import deepcopy
from uuid import uuid4

import pytest

from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.widgets.versions import apply_patches, spec_hash

from .helpers import col, create


def answer_source(h, answer):
    if answer == "key_number":
        return h.source([("AT", "2009-Q4", "30")], frequency="Q")
    if answer in ("series", "coverage", "widget_change"):
        return h.source([("AT", str(year), "30") for year in range(2010, 2013)])
    if answer == "comparison":
        return h.source([("AT", "2010", "30"), ("HU", "2010", "40")])
    comparison = answer == "verdict"
    columns = [col("subject"), col("statement")]
    if comparison:
        columns.append(col("statement_role"))
    rows = [dict(row_id=str(i), values=dict(subject="Synthetic subject", statement="Synthetic passage")
                 | ({"statement_role": role} if comparison else {}), cells={}, evidence_ids=[])
            for i, role in enumerate(("promise", "outcome"))]
    return h.store.save_result(h.context | {"idempotency_key": str(uuid4())}, dict(
        kind="record_detail", normalised_args={}, source_time_basis="captured", engine_version="test/1",
        status="success", output=rows, row_count=len(rows), columns=columns,
        render_tables={"row_lineage": {r["row_id"]: [] for r in rows}}), [])["handle"]


ANSWERS = {
    "key_number": {"key_number", "bar", "table"},
    "series": {"line", "bar", "table"},
    "coverage": {"line", "bar", "table"},
    "widget_change": {"line", "bar", "table"},
    "comparison": {"bar", "table"},
    "verdict": {"source_comparison", "table"},
    "record_list": {"table"},
    "passage": {"table"},
}


@pytest.mark.parametrize("answer,start,target", [
    (answer, start, target) for answer, presets in ANSWERS.items()
    for start in sorted(presets) for target in sorted(presets)
    if start != target or len(presets) == 1
])
def test_allowed_view_transition_matrix(service, h, answer, start, target):
    tools = WorkspaceTools(service)
    first = create(service, h, start, answer_source(h, answer))
    assert first["ok"], first
    wid = first["spec"]["id"]
    head = tools.read(h.context, wid)
    assert head["ok"], head
    assert set(head["interaction"]["allowed_presets"]) == ANSWERS[answer]

    def check_commit(before, result, preset):
        assert result["ok"], result
        assert result["version"]["version"] == before["version"]["version"] + 1
        assert result["spec"]["view"]["preset"] == preset
        assert result["presentation"]["view"]["preset"] == preset
        assert spec_hash(apply_patches(before["spec"], result["version"]["operations"])) == result["version"]["spec_hash"]
        saved = service.read(h.context, wid)
        assert saved["version"]["spec_hash"] == result["version"]["spec_hash"]
        assert saved["version"]["version"] == result["version"]["version"]

    if target == start:  # Table-only answers still exercise creation/materialization.
        return
    for preset in (target, start):
        before = deepcopy(head)
        switched = tools.control(h.ctx(head["spec"]["version"], control=True), wid,
                                 kind="view", preset=preset, base_period=None)
        check_commit(head, switched, preset)
        # Exercise a persisted undo, then roll back only the test probe so the
        # next forward switch does not depend on the intentionally deferred redo.
        with h.conn.transaction(force_rollback=True):
            undone = tools.undo(h.ctx(switched["spec"]["version"], control=True, origin="undo"), wid, "call")
            check_commit(switched, undone, before["spec"]["view"]["preset"])
            assert undone["version"]["spec_hash"] == before["version"]["spec_hash"]
        head = switched
    assert head["version"]["spec_hash"] == first["version"]["spec_hash"]


@pytest.mark.parametrize("preset,code", [("bogus", "INVALID_ARGUMENT"), ("key_number", "VIEW_INCOMPATIBLE"),
                                        ("line", "VIEW_INCOMPATIBLE")])
def test_control_failure_is_actionable_and_atomic(service, h, preset, code):
    first = (create(service, h, "key_number", answer_source(h, "key_number"))
             if preset == "line" else create(service, h))
    before = h.counts()
    failed = WorkspaceTools(service).control(h.ctx(1, control=True), first["spec"]["id"],
                                             kind="view", preset=preset, base_period=None)
    assert failed["code"] == code
    assert failed["field"] == "preset"
    assert "frozen contract" not in failed["message"]
    assert h.counts() == before
    assert service.read(h.context, first["spec"]["id"])["version"] == first["version"]
