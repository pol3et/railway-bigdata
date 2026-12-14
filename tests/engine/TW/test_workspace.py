"""Catch exposure, context substitution, duplicate writes and lossy tool replies."""
from tests.engine.PA.helpers import approved_call


import json
import socket
from copy import deepcopy
from uuid import uuid4

import pytest

from railway_engine.calculations.contracts import validator
from railway_engine.widgets.versions import WidgetVersions

from .fixtures import annotation, rescale

TOOLS = ("render_widget", "step_rescale", "step_append", "widget_annotate", "widget_reconfigure")


def create(server, h):
    return approved_call(server,
        "render_widget",
        {"handle": h.left, "preset": "line", "title": "Synthetic TW"},
        h.ctx(None),
    )


def test_model_tool_surface_has_only_cut_operations(implementation):
    server = implementation.WorkspaceTools(None)
    definitions = server.tools()
    assert tuple(t["name"] for t in definitions) == TOOLS
    for tool in definitions:
        schema = tool["inputSchema"]
        assert set(schema["properties"]) == set(schema["required"])
        assert schema["additionalProperties"] is False
        assert tool["annotations"] == {
            "readOnlyHint": False,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }
        assert len(tool["description"].split()) <= 60
    # A caller cannot mutate the process's discovery manifest.
    definitions[0]["inputSchema"]["properties"]["workspace_id"] = {}
    assert "workspace_id" not in server.tools()[0]["inputSchema"]["properties"]


@pytest.mark.parametrize(
    "key,value",
    [
        ("context", {}),
        ("workspace_id", str(uuid4())),
        ("base_version", 100),
        ("origin", "control"),
        ("task", "verdict"),
        ("idempotency_key", "forged"),
        ("source_asof", "2000-01-01T00:00:00Z"),
        ("tool_call_id", str(uuid4())),
    ],
)
def test_injected_context_cannot_be_overridden(server, h, key, value):
    before = h.counts()
    args = {"handle": h.left, "preset": "line", "title": None, key: value}
    result = approved_call(server, "render_widget", args, h.ctx(None))
    assert result["ok"] is False and result["code"] == "INVALID_ARGUMENT"
    validator("schema/widget-error.schema.json").validate(result)
    assert h.counts() == before


def test_request_duplicate_same_version(server, h):
    args = {"handle": h.left, "preset": "line", "title": None}
    ctx = h.ctx(None)
    frozen = deepcopy(ctx)
    first = approved_call(server, "render_widget", args, ctx)
    assert first["ok"], first
    counts = h.counts()
    assert approved_call(server, "render_widget", args, ctx) == first
    assert h.counts() == counts and ctx == frozen
    wid = first["data"]["widget_id"]
    edit_context = h.ctx(1)
    edit = approved_call(server, "step_rescale", rescale(wid), edit_context)
    assert edit["ok"] and edit["data"]["version"] == 2, edit
    approved_call(server, "widget_annotate", annotation(wid), h.ctx(2))
    counts = h.counts()
    assert approved_call(server, "step_rescale", rescale(wid), edit_context) == edit
    assert h.counts() == counts
    mismatch = approved_call(server, "step_rescale", rescale(wid, scale="10"), edit_context)
    assert mismatch["code"] == "INVALID_ARGUMENT"
    assert h.counts() == counts


def test_user_controls_never_in_prompt(server, h):
    forbidden = (
        "widget_undo",
        "widget_view",
        "control_patch",
        "request_fetch",
        "query_sql",
        "docs_read",
    )
    names = [t["name"] for t in server.tools()]
    before = h.counts()
    for name in forbidden:
        assert name not in names
        result = approved_call(server, name, {}, h.ctx(None))
        assert result["code"] == "UNSUPPORTED_FEATURE"
    assert h.counts() == before
    first = create(server, h)
    wid = first["data"]["widget_id"]
    indexed = approved_call(server, "step_rescale", rescale(wid), h.ctx(1))
    assert indexed["data"]["version"] == 2
    reply = server.control(
        h.ctx(2, control=True), wid, kind="base_period", preset=None, base_period="2015"
    )
    assert reply["ok"] and reply["version"]["version"] == 3, reply
    reply = server.control(
        h.ctx(3, control=True), wid, kind="view", preset="table", base_period=None
    )
    assert reply["ok"] and reply["version"]["version"] == 4, reply
    undo = server.undo(h.ctx(4, control=True, origin="undo"), wid, scope="call")
    assert undo["ok"] and undo["version"]["version"] == 5, undo
    assert undo["spec"]["view"]["preset"] == "line"


def test_stale_error_envelope_unchanged(server, h):
    first = create(server, h)
    wid = first["data"]["widget_id"]
    assert approved_call(server, "step_rescale", rescale(wid), h.ctx(1))["ok"]
    stale = h.ctx(1)
    before = h.counts()
    expected = WidgetVersions(h.conn).call("widget_annotate", annotation(wid), stale)
    assert expected["code"] == "STALE_VERSION"
    assert approved_call(server, "widget_annotate", annotation(wid), stale) == expected
    validator("schema/widget-error.schema.json").validate(expected)
    assert h.counts() == before


def test_no_outbound_network(server, h, monkeypatch):
    def blocked(*args, **kwargs):
        pytest.fail("Workspace operations attempted outbound network access")

    monkeypatch.setattr(socket.socket, "connect", blocked)
    monkeypatch.setattr(socket, "create_connection", blocked)
    first = create(server, h)
    # Creation belongs to the preceding task; turn undo targets only the follow-up.
    h.turn = str(uuid4())
    h.run = h.new_run(h.turn)
    h.seq = 0
    wid = first["data"]["widget_id"]
    assert approved_call(server, "step_rescale", rescale(wid), h.ctx(1))["ok"]
    assert approved_call(server,
        "step_append",
        {"widget_id": wid, "handle": h.right, "position": "auto", "show": True},
        h.ctx(2),
    )["ok"]
    assert approved_call(server,
        "widget_annotate",
        annotation(wid, kind="status_callout", status="estimated"),
        h.ctx(3),
    )["ok"]
    assert server.undo(h.ctx(4, control=True, origin="undo"), wid, scope="turn")["ok"]


def test_compact_result_schema_and_three_calls_one_turn(server, h):
    first = create(server, h)
    wid = first["data"]["widget_id"]
    replies = [first]
    replies.append(approved_call(server, "step_rescale", rescale(wid), h.ctx(1)))
    replies.append(
        approved_call(server,
            "step_append",
            {"widget_id": wid, "position": "auto", "show": True, "handle": h.right},
            h.ctx(2, resume=True),
        )
    )
    replies.append(
        approved_call(server,
            "widget_annotate",
            annotation(wid, kind="status_callout", status="estimated"),
            h.ctx(3),
        )
    )
    assert [r["data"]["version"] for r in replies] == [1, 2, 3, 4]
    for reply, tool in zip(
        replies, TOOLS[:1] + ("step_rescale", "step_append", "widget_annotate")
    ):
        validator("schema/result.schema.json").validate(reply)
        assert reply["kind"] == tool and reply["handle_kind"] == "widget"
        assert reply["preview_count"] == 0
        assert "table" not in reply["data"] and "spec" not in reply["data"]
        assert len(json.dumps(reply).encode()) <= 8000
    full = server.read(h.context, wid, 4)
    assert full["ok"] and len(full["execution"]["table"]) == 28
    assert full["version"]["turn_id"] is None  # Human acceptance is a direct action.
    assert replies[-1]["data"]["series"] == ["A", "B"]


def test_model_cannot_use_direct_context(server, h):
    before = h.counts()
    reply = approved_call(server,
        "render_widget",
        {"handle": h.left, "preset": "line", "title": None},
        h.ctx(None, control=True, origin="template"),
    )
    assert reply["ok"] is False and reply["code"] == "INVALID_ARGUMENT"
    assert h.counts() == before


@pytest.mark.parametrize("preset", ["table", "auto"])
def test_scoped_handles_cannot_be_transferred(server, h, preset):
    other = h.context | {"idempotency_key": uuid4().hex}
    other["conversation_id"] = str(
        h.store.create_conversation(other, "Another TW conversation")
    )
    ctx = h.ctx(None) | {"conversation_id": other["conversation_id"]}
    before = h.counts()
    result = approved_call(server,
        "render_widget", {"handle": h.left, "preset": preset, "title": None}, ctx
    )
    assert not result["ok"] and result["code"] == "SCOPE_MISMATCH"
    assert h.counts() == before


def test_projection_failure_cannot_commit_a_widget(server, h, monkeypatch):
    import railway_engine.tools.workspace.service as module
    from railway_engine.calculations import CalculationError

    def refuse(*args):
        raise CalculationError("INVALID_ARGUMENT", "Projection refused this result.")

    monkeypatch.setattr(module, "compact", refuse)
    before = h.counts()
    result = create(server, h)
    assert result["code"] == "INVALID_ARGUMENT"
    assert h.counts() == before


def test_compact_labels_and_diagnostics_are_bounded(implementation):
    # The complete result is synthetic input to the projection boundary. Its
    # 50k-row table must never be copied into the compact response.
    from railway_engine.tools.workspace.service import compact

    labels = ["x" * 120 + str(i) for i in range(300)]
    full = {
        "ok": True,
        "handle": "h_fixture",
        "version": {"version": 1},
        "spec": {
            "id": str(uuid4()),
            "view": {"preset": "line", "slots": {"series": "geo"}},
        },
        "execution": {
            "table": [{"values": {"geo": label}} for label in labels],
            "diagnostics": [
                {
                    "code": "MIXED_STATUS",
                    "message": "é" * 1000,
                    "step_id": None,
                    "affected_count": 300,
                    "row_ids": ["r" + str(i) for i in range(256)],
                }
            ]
            * 100,
        },
    }
    before = deepcopy(full)
    result = compact("render_widget", full, {"source_asof": "2026-11-15T00:00:00Z"})
    validator("schema/result.schema.json").validate(result)
    assert len(json.dumps(result, ensure_ascii=False).encode()) <= 8000
    assert len(result["data"]["series"]) == len(set(result["data"]["series"]))
    assert result["limitations"]
    assert full == before


def test_only_existing_function_privileges_are_needed(server, h):
    from psycopg import sql

    role = "tw_test_" + uuid4().hex
    h.conn.execute(sql.SQL("CREATE ROLE {}").format(sql.Identifier(role)))
    h.conn.execute(
        sql.SQL("GRANT rail_step_runner, rail_widget_writer TO {}").format(
            sql.Identifier(role)
        )
    )
    ctx = h.ctx(None)
    h.conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
    result = approved_call(server,
        "render_widget", {"handle": h.left, "preset": "line", "title": None}, ctx
    )
    assert result["ok"], result
    wid = result["data"]["widget_id"]
    h.conn.execute("RESET ROLE")
    edit_context = h.ctx(1)
    h.conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
    result = server.call("step_rescale", rescale(wid), edit_context)
    assert result["code"] == "APPROVAL_REQUIRED", result
    assert server.read(h.context,wid)["spec"]["version"] == 1


def test_abbreviated_diagnostic_row_ids_are_marked(implementation):
    from railway_engine.tools.workspace.service import compact

    full = {
        "ok": True,
        "handle": "h_fixture",
        "version": {"version": 1},
        "spec": {
            "id": str(uuid4()),
            "view": {"preset": "line", "slots": {"series": "geo"}},
        },
        "execution": {
            "table": [{"values": {"geo": "A"}} for _ in range(12)],
            "diagnostics": [
                {
                    "code": "MIXED_STATUS",
                    "message": "Mixed statuses.",
                    "step_id": None,
                    "affected_count": 12,
                    "row_ids": ["r" + str(i) for i in range(12)],
                }
            ],
        },
    }
    result = compact("render_widget", full, {"source_asof": "2026-11-15T00:00:00Z"})
    assert result["data"]["diagnostics"][0]["affected_count"] == 12
    assert len(result["data"]["diagnostics"][0]["row_ids"]) == 8
    assert result["limitations"]
    assert len(full["execution"]["diagnostics"][0]["row_ids"]) == 12
