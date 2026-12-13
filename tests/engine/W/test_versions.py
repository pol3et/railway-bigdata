"""Catch lost transactions, wrong undo boundaries, unsafe edits and lost evidence."""
from tests.engine.PA.helpers import approved_call


from uuid import uuid4

import pytest
from .helpers import annotation, content, create, followup, rescale

from railway_engine.calculations.contracts import validator


def test_three_calls_one_turn_and_replay_hashes(service, h):
    from railway_engine.widgets.versions import apply_patches, spec_hash

    versions = followup(service, h)
    assert [r["version"]["version"] for r in versions] == [1, 2, 3, 4]
    assert {r["version"]["turn_id"] for r in versions[1:]} == {None}  # Human application has its own transaction.
    replay = versions[0]["spec"]
    for result in versions[1:]:
        replay = apply_patches(replay, result["version"]["operations"])
        assert spec_hash(replay) == result["version"]["spec_hash"]
        validator("schema/widget.schema.json#/$defs/VersionEntry").validate(
            result["version"]
        )
    values = [
        r["cells"][versions[-1]["spec"]["view"]["slots"]["y"]]["value"]
        for r in versions[-1]["execution"]["table"]
    ]
    assert values == ["100", "125", "150", "100", "150", "200"]
    assert service.events(h.context, versions[0]["spec"]["id"], after_version=1) == [
        e for r in versions[1:] for e in r["events"]
    ]


def test_turn_undo_restores_pre_turn_spec(service, h):
    versions = followup(service, h)
    wid = versions[0]["spec"]["id"]
    undone = service.undo(h.ctx(4, control=True, origin="undo"), wid, "turn")
    assert undone["version"]["version"] == 5
    assert content(undone["spec"]) == content(versions[0]["spec"])
    assert undone["version"]["data_hash"] == versions[0]["version"]["data_hash"]
    assert undone["version"]["reverts"] == [
        r["version"]["widget_version_id"] for r in versions[1:]
    ]
    event = undone["events"][1]
    assert event["type"] == "widget.reverted"
    assert event["data"]["reverted_actor_kinds"] == ["user"]
    assert event["data"]["seconds_since_reverted_commit"] >= 0


def test_call_undo_distinct_from_turn_undo(service, h):
    versions = followup(service, h)
    result = service.undo(
        h.ctx(4, control=True, origin="undo"), versions[0]["spec"]["id"], "call"
    )
    assert content(result["spec"]) == content(versions[2]["spec"])
    assert result["version"]["reverts"] == [versions[3]["version"]["widget_version_id"]]


def test_stale_version_no_write(service, h):
    first = create(service, h)
    wid = first["spec"]["id"]
    approved_call(service, "step_rescale", rescale(wid), h.ctx(1))
    before = h.counts()
    result = approved_call(service, "widget_annotate", annotation(wid), h.ctx(1))
    assert result["code"] == "STALE_VERSION"
    validator("schema/widget-error.schema.json").validate(result)
    assert h.counts() == before


def test_duplicate_call_same_version(service, h):
    from railway_engine.widgets.versions import WidgetVersions

    first = create(service, h)
    wid, ctx = first["spec"]["id"], h.ctx(1)
    result = approved_call(service, "step_rescale", rescale(wid), ctx)
    approved_call(service, "widget_annotate", annotation(wid), h.ctx(2))
    before = h.counts()
    assert WidgetVersions(h.conn).call("step_rescale", rescale(wid), ctx) == result
    assert h.counts() == before
    assert (
        approved_call(service, "step_rescale", rescale(wid, base_period="2015"), ctx)["code"]
        == "INVALID_ARGUMENT"
    )
    assert h.counts() == before


@pytest.mark.parametrize(
    "operation",
    [
        "missing_base",
        "zero_base",
        "definition",
        "column",
        "extra",
        "unsupported",
        "duplicate",
        "unknown_status",
    ],
)
def test_failed_guard_no_head_change(service, h, operation):
    handle = (
        h.source([("A", "2010", "0"), ("A", "2023", "20")])
        if operation == "zero_base"
        else h.left
    )
    first = create(service, h, handle=handle)
    wid = first["spec"]["id"]
    tool, args, code = "step_rescale", rescale(wid), "BASE_ZERO"
    if operation == "missing_base":
        args["base_period"] = "2000"
        code = "BASE_MISSING"
    if operation == "definition":
        tool, args, code = (
            "step_append",
            {
                "widget_id": wid,
                "position": "auto",
                "show": True,
                "handle": h.source([("B", "2010", "2")], definition="different"),
            },
            "DEFINITION_DIFFERS",
        )
    if operation == "column":
        args["field"] = "bogus"
        code = "COLUMN_NOT_AT_POSITION"
    if operation == "extra":
        args["sql"] = "drop table"
        code = "INVALID_ARGUMENT"
    if operation == "unsupported":
        tool = "step_filter"
        code = "UNSUPPORTED_FEATURE"
    if operation == "duplicate":
        tool, args, code = (
            "step_append",
            {"widget_id": wid, "position": "auto", "show": True, "handle": h.left},
            "DUPLICATE_KEYS",
        )
    if operation == "unknown_status":
        tool, args, code = (
            "widget_annotate",
            annotation(wid, kind="status_callout", status="estimated"),
            "UNKNOWN_STATUS_GROUP",
        )
    before = h.counts()
    result = approved_call(service, tool, args, h.ctx(1))
    assert result["code"] == code, result
    assert h.counts() == before
    assert service.read(h.context, wid)["version"]["version"] == 1


def test_control_commit_has_no_turn(service, h):
    first = create(service, h)
    wid = first["spec"]["id"]
    approved_call(service, "step_rescale", rescale(wid), h.ctx(1))
    result = service.control(
        h.ctx(2, control=True), wid, kind="base_period", preset=None, base_period="2015"
    )
    assert result["version"]["origin"] == "control"
    assert result["version"]["turn_id"] is None and result["version"]["call_id"] is None
    assert result["version"]["summary"] == "index base: 2010 → 2015"
    assert [
        r["cells"][result["spec"]["view"]["slots"]["y"]]["value"]
        for r in result["execution"]["table"]
    ] == ["80", "100", "120"]
    assert result["spec"]["params"][0]["value"] == "2015"
    assert result["spec"]["view"]["ir"]["axes"]["y"]["title"] == "index, 2015 = 100"
    switched = service.control(
        h.ctx(3, control=True), wid, kind="view", preset="table", base_period=None
    )
    assert (
        switched["version"]["version"] == 4
        and switched["spec"]["view"]["preset"] == "table"
    )


def test_explain_has_value_and_base_citations(service, h):
    first, _second, _third, fourth = followup(service, h)
    row = fourth["execution"]["table"][2]
    result = service.explain(
        h.context,
        first["spec"]["id"],
        4,
        row["row_id"],
        fourth["spec"]["view"]["slots"]["y"],
    )
    validator("schema/widget.schema.json#/$defs/ExplainResult").validate(result)
    assert {"value", "base"} <= {x["role"] for x in result["inputs"]}
    assert {x["locator_summary"] for x in result["citations"]} == {"A 2010", "A 2023"}
    assert {x["value"] for x in result["derivation"]["inputs"]} == {"20", "30"}
    assert all(
        x["open_route"] == "/api/evidence/" + x["evidence_id"]
        for x in result["citations"]
    )


def test_render_retry_recovers_original_widget(service, h):
    from railway_engine.widgets.versions import WidgetVersions

    ctx = h.ctx(None, control=True, origin="template")
    args = {"handle": h.left, "preset": "line", "title": None}
    first = approved_call(service, "render_widget", args, ctx)
    before = h.counts()
    assert WidgetVersions(h.conn).call("render_widget", args, ctx) == first
    assert h.counts() == before


def test_result_failure_rolls_back_widget_and_head(service, h, monkeypatch):
    original = service.store.append_widget_version

    def broken(*args, **kw):
        original(*args, **kw)
        raise RuntimeError("publication interrupted")

    monkeypatch.setattr(service.store, "append_widget_version", broken)
    before = h.counts()
    with pytest.raises(RuntimeError, match="interrupted"):
        create(service, h)
    assert h.counts() == before


def test_scope_and_context_injection_no_write(service, h):
    first = create(service, h)
    before = h.counts()
    ctx = h.ctx(1)
    ctx["workspace_id"] = str(uuid4())
    result = approved_call(service, "step_rescale", rescale(first["spec"]["id"]), ctx)
    assert result["code"] == "SCOPE_MISMATCH"
    assert h.counts() == before
    ctx = h.ctx(1)
    ctx["turn_id"] = str(uuid4())
    assert (
        approved_call(service, "step_rescale", rescale(first["spec"]["id"]), ctx)["code"]
        == "INVALID_ARGUMENT"
    )


def test_coupled_updates_inverse_and_hidden_step(service, h):
    from railway_engine.widgets.versions import apply_patches

    first = create(service, h)
    result = approved_call(service, "step_rescale", rescale(first["spec"]["id"]), h.ctx(1))
    assert result["version"]["coupled_updates"]
    assert result["spec"]["annotations"][0]["value"] == "100"
    assert (
        result["spec"]["controls"][0]["param_id"] == result["spec"]["params"][0]["id"]
    )
    restored = apply_patches(result["spec"], result["version"]["inverse_operations"])
    assert content(restored) == content(first["spec"])
    hidden = approved_call(service,
        "step_rescale",
        rescale(first["spec"]["id"], show=False, base_period="2015"),
        h.ctx(2),
    )
    assert hidden["spec"]["view"] == result["spec"]["view"]


@pytest.mark.parametrize("preset", ["line", "bar", "table", "key_number"])
def test_direct_projection_has_no_default_steps(service, h, preset):
    handle = h.source([("A", "2023", "30")]) if preset == "key_number" else h.left
    result = create(service, h, preset, handle)
    assert result["ok"] and not result["spec"]["steps"]
    validator("schema/widget.schema.json").validate(result["spec"])
    validator("schema/execution.schema.json").validate(result["execution"])
    assert result["spec"]["view"]["preset"] == preset


def test_key_number_cannot_silently_select_last(service, h):
    before = h.counts()
    result = create(service, h, "key_number")
    assert result["code"] == "VIEW_INCOMPATIBLE"
    assert h.counts() == before
