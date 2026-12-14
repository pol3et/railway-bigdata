"""Real W/S/V integration; no model and no substitute version store."""

from dataclasses import asdict
from uuid import uuid4

from db.tests.T.conftest import Factory
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions import WidgetVersions

from .fixtures import source


def test_chat_index_stops_before_base_control_without_approval(connection):
    conn = connection
    store = ServingStore(conn)
    workspace = str(
        conn.execute(
            "INSERT INTO app.workspace(slug,name,kind) VALUES (%s,'VW synthetic','test') RETURNING id",
            ("vw-" + uuid4().hex,),
        ).fetchone()[0]
    )
    user = str(
        conn.execute(
            "INSERT INTO app.user_account(display_name,platform_role) VALUES ('VW synthetic','editor') RETURNING id"
        ).fetchone()[0]
    )
    context = {
        "workspace_id": workspace,
        "user_id": user,
        "conversation_id": None,
        "agent_run_id": None,
        "task_id": None,
        "turn_id": None,
        "tool_call_id": None,
        "idempotency_key": str(uuid4()),
        "origin": "template",
        "base_version": None,
        "task": None,
        "source_asof": "2026-11-15T00:00:00Z",
        "system_asof": "2099-01-01T00:00:00Z",
    }
    context["conversation_id"] = str(store.create_conversation(context, "VW synthetic"))
    src = source()
    # Use the merged T publication fixture, including real source/retention and
    # canonical record IDs. S/W never receive invented provenance references.
    factory = Factory(conn)
    edition, evidence, _ = factory.edition()
    reading = factory.reading(edition)
    factory.publish(
        reading,
        observations=[
            factory.obs(
                evidence, value=r["values"]["value"], period=r["values"]["period"]
            )
            for r in src.table
        ],
    )
    records = dict(
        conn.execute(
            "SELECT period_key,id FROM stats.observation WHERE series_id=%s",
            (factory.series,),
        ).fetchall()
    )
    for row in src.table:
        row["evidence_ids"] = [str(evidence)]
        src.row_lineage[row["row_id"]] = [
            {
                "record_id": str(records[row["values"]["period"]]),
                "role": "value",
                "step_id": None,
                "decision_id": None,
            }
        ]
    metadata = {
        k: v
        for k, v in asdict(src).items()
        if k not in ("table", "columns", "row_lineage")
    }
    handle = store.save_result(
        context,
        {
            "kind": "stats_query",
            "normalised_args": {},
            "source_time_basis": "captured",
            "engine_version": "synthetic/1",
            "columns": src.columns,
            "status": "success",
            "output": src.table,
            "row_count": len(src.table),
            "coverage": {},
            "warnings": [],
            "catalog_refs": [],
            "render_tables": {
                "source_metadata": metadata,
                "row_lineage": src.row_lineage,
                "citations": [],
            },
        },
        [],
    )["handle"]
    service = WidgetVersions(conn)
    first = service.call(
        "render_widget",
        {"handle": handle, "preset": "line", "title": "Synthetic traffic"},
        context | {"idempotency_key": str(uuid4())},
    )
    assert first["ok"], first.get("message", first)
    wid = first["spec"]["id"]
    task = str(uuid4())
    message = store.append_user_message(
        context, {"role": "user", "parts": [], "client_request_id": uuid4().hex}
    )
    run = store.start_run(
        context | {"task_id": task},
        {
            "trigger_message_id": message["id"],
            "client_request_id": uuid4().hex,
            "model_profile": "synthetic",
            "prompt_profile": "edit",
            "budget_profile": "standard",
            "prompt_manifest_version": "1",
            "runtime_version": "test",
        },
    )
    chat = context | {
        "origin": "chat",
        "base_version": 1,
        "task_id": task,
        "turn_id": task,
        "agent_run_id": run["id"],
        "idempotency_key": str(uuid4()),
    }
    call = store.record_tool_call(
        chat,
        {
            "seq": 1,
            "attempt_no": 1,
            "mcp_server": "rail-workspace",
            "tool_name": "step_rescale",
            "contract_version": "1",
            "args": {},
            "allowed": True,
            "status": "ok",
        },
    )
    chat["tool_call_id"] = call["id"]
    indexed = service.call(
        "step_rescale",
        {
            "widget_id": wid,
            "position": "auto",
            "show": True,
            "field": None,
            "method": "index_base",
            "base_period": "2010",
            "base_item": None,
            "per": None,
            "scale": None,
        },
        chat,
    )
    assert not indexed["ok"] and indexed["code"] == "APPROVAL_REQUIRED", indexed
    proposals = conn.execute(
        """SELECT id::text,status,request->>'tool',widget_id::text,
        preview->>'base_version',decided_at,applied_at FROM serve.approval
        WHERE workspace_id=%s AND conversation_id=%s""",
        (workspace, context["conversation_id"]),
    ).fetchall()
    assert proposals == [(indexed["item_id"], "pending", "step_rescale", wid, "1", None, None)]
    unchanged = service.read(context, wid)
    assert unchanged["spec"] == first["spec"]
    assert unchanged["execution"]["row_lineage"] == first["execution"]["row_lineage"]
    assert conn.execute(
        "SELECT count(*) FROM serve.widget_version WHERE widget_id=%s", (wid,)
    ).fetchone()[0] == 1
    model_count = conn.execute("SELECT count(*) FROM ops.model_call").fetchone()[0]
    # A proposal has not installed an index or enabled its direct base control.
    control = context | {
        "origin": "control", "base_version": 1, "idempotency_key": str(uuid4())
    }
    blocked = service.control(control, wid, kind="base_period", preset=None, base_period="2011")
    assert not blocked["ok"] and blocked["code"] == "ITEM_NOT_FOUND", blocked
    assert service.read(context, wid)["spec"] == first["spec"]
    assert conn.execute("SELECT count(*) FROM ops.model_call").fetchone()[0] == model_count == 0
