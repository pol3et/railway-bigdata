"""Synthetic contract tests. Assertions exercise SQL constraints, not source text."""

from contextlib import contextmanager
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
import pytest


@contextmanager
def rejected(db, error=psycopg.errors.ForeignKeyViolation):
    with pytest.raises(error):
        with db.transaction():
            yield
            db.execute("SET CONSTRAINTS ALL IMMEDIATE")


def insert(db, table, returning="id", **values):
    return db.execute(
        sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING {}").format(
            sql.Identifier(*table.split(".")),
            sql.SQL(",").join(map(sql.Identifier, values)),
            sql.SQL(",").join(sql.Placeholder() for _ in values),
            sql.Identifier(returning),
        ), tuple(values.values()),
    ).fetchone()[0]


def workspace(db):
    return insert(db, "app.workspace", slug="dc-" + uuid4().hex, name="DC synthetic", kind="test")


@pytest.fixture
def graph(db):
    ws, other = workspace(db), workspace(db)
    user = insert(db, "app.user_account", display_name="Synthetic DC user", platform_role="editor")
    conversation = insert(db, "conv.conversation", workspace_id=ws, created_by=user, title="DC")
    message = insert(db, "conv.message", workspace_id=ws, conversation_id=conversation,
                     seq=1, role="user", author_user_id=user, client_request_id="request-1")
    task = uuid4()
    run = insert(db, "conv.agent_run", workspace_id=ws, conversation_id=conversation,
                 task_id=task, trigger_message_id=message, client_request_id="request-1",
                 status="running", model_profile="synthetic", prompt_profile="evidence",
                 budget_profile="standard", prompt_manifest_version="test", runtime_version="test")
    call = insert(db, "conv.tool_call", workspace_id=ws, agent_run_id=run, seq=1, attempt_no=1,
                  mcp_server="rail-evidence", tool_name="stats_query", contract_version="1",
                  args=Jsonb({}), args_digest="a" * 64, allowed=True,
                  prerequisites_checked=Jsonb([]), status="ok", system_asof="2026-11-15T00:00:00Z")
    widget = insert(db, "serve.widget", workspace_id=ws, created_by=user,
                    title="DC widget", origin_conversation_id=conversation)
    report = insert(db, "serve.report", workspace_id=ws, created_by=user, title="DC report")
    return dict(ws=ws, other=other, user=user, conversation=conversation,
                message=message, task=task, run=run, call=call, widget=widget, report=report)


def result(db, g, **overrides):
    values = dict(workspace_id=g["ws"], conversation_id=g["conversation"],
                  agent_run_id=g["run"], tool_call_id=g["call"],
                  handle="h_" + uuid4().hex, kind="stats_query", normalised_args=Jsonb({}),
                  source_asof="2026-11-15T00:00:00Z", source_time_basis="captured_at",
                  system_asof="2026-11-15T00:00:00Z", engine="postgres", engine_version="test",
                  status="success", output=Jsonb([]), row_count=0,
                  input_manifest_digest="a" * 64, output_digest="b" * 64)
    values.update(overrides)
    return insert(db, "serve.derived_result", **values)


def version(db, g, number=1, parent_id=None, **overrides):
    values = dict(workspace_id=g["ws"], widget_id=g["widget"], version=number,
                  parent_version=number - 1 if number > 1 else None, parent_version_id=parent_id,
                  edit_id=uuid4(), turn_id=g["task"], agent_run_id=g["run"], call_id=g["call"],
                  actor="agent", origin="chat", summary="Synthetic edit", spec=Jsonb({}),
                  schema_version=2, spec_hash="a" * 64, data_hash="b" * 64, metadata_hash="c" * 64)
    values.update(overrides)
    return insert(db, "serve.widget_version", returning="widget_version_id", **values)


def test_cross_workspace_child_rejected(db, graph):
    g = graph
    with rejected(db):
        insert(db, "conv.message", workspace_id=g["other"], conversation_id=g["conversation"], seq=2, role="notice")
    with rejected(db):
        insert(db, "conv.feedback", workspace_id=g["other"], conversation_id=g["conversation"],
               message_id=g["message"], agent_run_id=g["run"], user_id=g["user"],
               polarity="like", target_kind="message", target_id=str(g["message"]))
    with rejected(db):
        version(db, g, workspace_id=g["other"])


def test_result_handle_unique_and_scoped(db, graph):
    g = graph
    handle = "h_" + uuid4().hex
    rid = result(db, g, handle=handle)
    with rejected(db, psycopg.errors.UniqueViolation):
        result(db, g, handle=handle)
    with rejected(db):
        result(db, g, workspace_id=g["other"])
    assert db.execute("SELECT id FROM serve.derived_result WHERE workspace_id=%s AND conversation_id=%s AND handle=%s",
                      (g["ws"], g["conversation"], handle)).fetchone() == (rid,)
    assert db.execute("SELECT id FROM serve.derived_result WHERE workspace_id=%s AND handle=%s",
                      (g["other"], handle)).fetchone() is None


def test_widget_version_is_append_only(db, graph):
    g = graph
    v1 = version(db, g)
    v2 = version(db, g, 2, v1)
    for statement in ("UPDATE serve.widget_version SET summary='changed'", "DELETE FROM serve.widget_version"):
        with rejected(db, psycopg.errors.ObjectNotInPrerequisiteState):
            db.execute(statement)
    with rejected(db, psycopg.errors.UniqueViolation):
        version(db, g, 2, v1)
    assert db.execute("SELECT version,widget_version_id FROM serve.widget_version ORDER BY version").fetchall() == [(1, v1), (2, v2)]


def test_report_pins_widget_version(db, graph):
    g = graph
    v1 = version(db, g)
    insert(db, "serve.report_version", returning="version", workspace_id=g["ws"], report_id=g["report"],
           version=1, actor="user", actor_id=g["user"], origin="control", layout_hash="d" * 64)
    item = dict(workspace_id=g["ws"], report_id=g["report"], version=1,
                item_key="tile", kind="widget", widget_id=g["widget"], widget_version=1)
    insert(db, "serve.report_item", returning="item_key", **item)
    version(db, g, 2, v1)
    assert db.execute("SELECT widget_version FROM serve.report_item WHERE report_id=%s", (g["report"],)).fetchone() == (1,)
    with rejected(db):
        insert(db, "serve.report_item", returning="item_key", **dict(item, item_key="bad", widget_version=3))
    with rejected(db):
        insert(db, "serve.report_item", returning="item_key", **dict(item, item_key="other", workspace_id=g["other"]))
    with rejected(db, psycopg.errors.CheckViolation):
        insert(db, "serve.report_item", returning="item_key", **dict(item, item_key="half", widget_version=None))


def test_model_call_cross_refs(db, graph):
    g = graph
    values = dict(workspace_id=g["ws"], agent_run_id=g["run"], tool_call_id=g["call"],
                  role_label="analyst", model_profile="synthetic", provider="synthetic", model_id="synthetic",
                  prompt_version="test", role_setting_version="test", input_digest="a" * 64, status="ok")
    insert(db, "ops.model_call", **values)
    for changes in (dict(workspace_id=g["other"]), dict(agent_run_id=uuid4()),
                    dict(tool_call_id=uuid4())):
        with rejected(db):
            insert(db, "ops.model_call", **dict(values, **changes))
    # Reading references belong to job calls, not interactive agent calls (PD-F).
    processor = insert(db, "ops.processor", returning="processor_key", processor_key="test.dc@1",
                       owner_role="data_owner", lane="cpu", queue_key="dc_test", priority_class="admin",
                       max_attempts=1, backoff=Jsonb({}), timeout_s=60, heartbeat_s=10,
                       idempotency_template="test:{id}", payload_schema=Jsonb({}), result_schema=Jsonb({}),
                       cost_class="none", concurrency_cap=1, network="none", event_fields=Jsonb({}),
                       handler="synthetic:handler", test_ref="db/tests/DC")
    job_run = insert(db, "ops.run", workspace_id=g["ws"], processor_key=processor,
                     trigger="manual", requested_by_kind="system", lane="cpu", queue_key="dc_test",
                     priority=80, idempotency_key=uuid4().hex, payload=Jsonb({}), max_attempts=1)
    reading = insert(db, "core.reading", processor_key=processor, processor_version="1",
                     config_digest="c" * 64, role="inference", run_id=job_run, status="running", reason="initial")
    job_values = dict(values, agent_run_id=None, tool_call_id=None, run_id=job_run, reading_id=reading)
    insert(db, "ops.model_call", **job_values)
    with rejected(db):
        insert(db, "ops.model_call", **dict(job_values, reading_id=uuid4()))


def test_message_request_id_duplicate(db, graph):
    g = graph
    with rejected(db, psycopg.errors.UniqueViolation):
        insert(db, "conv.message", workspace_id=g["ws"], conversation_id=g["conversation"],
               seq=2, role="user", client_request_id="request-1")
    # Optional IDs do not prohibit notices or a request in another conversation.
    insert(db, "conv.message", workspace_id=g["ws"], conversation_id=g["conversation"], seq=2, role="notice")
    insert(db, "conv.message", workspace_id=g["ws"], conversation_id=g["conversation"], seq=3, role="notice")
    other_conversation = insert(db, "conv.conversation", workspace_id=g["ws"], created_by=g["user"], title="Other")
    insert(db, "conv.message", workspace_id=g["ws"], conversation_id=other_conversation,
           seq=1, role="user", client_request_id="request-1")


def test_all_workspace_children_have_composite_keys(db):
    # Removing workspace_id from ANY FK to a scoped parent would fail this audit.
    rows = db.execute("""
        SELECT c.conrelid::regclass::text, c.conname,
               ARRAY(SELECT a.attname FROM unnest(c.conkey) WITH ORDINALITY k(n,ord)
                     JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=k.n ORDER BY k.ord)
        FROM pg_constraint c JOIN pg_class child ON child.oid=c.conrelid
        JOIN pg_namespace n ON n.oid=child.relnamespace
        WHERE c.contype='f' AND n.nspname IN ('conv','serve','ops','acq')
          AND EXISTS (SELECT 1 FROM pg_attribute a WHERE a.attrelid=c.confrelid
                      AND a.attname='workspace_id' AND NOT a.attisdropped)
    """).fetchall()
    assert rows, "No scoped foreign keys exist"
    assert all("workspace_id" in cols for _, _, cols in rows), rows
    counts = db.execute("""SELECT table_schema,count(*) FROM information_schema.tables
                           WHERE table_schema IN ('conv','serve') AND table_type='BASE TABLE'
                           GROUP BY table_schema ORDER BY table_schema""").fetchall()
    assert counts == [("conv", 7), ("serve", 7)]


@pytest.mark.parametrize("table", ["widget_version", "report_version", "report_item", "result_input"])
def test_immutable_snapshot_truncate_rejected(db, table):
    with rejected(db, psycopg.errors.ObjectNotInPrerequisiteState):
        db.execute(sql.SQL("TRUNCATE {} CASCADE").format(sql.Identifier("serve", table)))


def test_table_ownership_is_data_owner(db):
    rows = db.execute("SELECT schemaname,tablename,tableowner FROM pg_tables WHERE schemaname IN ('conv','serve')").fetchall()
    assert len(rows) == 14
    assert all(owner == "data_owner" for _, _, owner in rows), rows


def test_parent_identity_and_task_cannot_be_substituted(db, graph):
    g = graph
    first = version(db, g)
    with rejected(db):
        version(db, g, 2, uuid4())
    with rejected(db):
        version(db, g, 2, first, turn_id=uuid4())
    with rejected(db, psycopg.errors.CheckViolation):
        version(db, g, 3, first, parent_version=1)
    # A user control does not need a chat run or task.
    version(db, g, 2, first, turn_id=None, agent_run_id=None, call_id=None,
            actor="user", actor_id=g["user"], origin="control")


def test_result_cannot_borrow_another_conversation_run(db, graph):
    g = graph
    other = insert(db, "conv.conversation", workspace_id=g["ws"], created_by=g["user"], title="Other")
    with rejected(db):
        result(db, g, conversation_id=other)


def test_feedback_is_a_bounded_append_only_event(db, graph):
    g = graph
    values = dict(workspace_id=g["ws"], conversation_id=g["conversation"], message_id=g["message"],
                  agent_run_id=g["run"], user_id=g["user"], target_kind="message", target_id=str(g["message"]))
    insert(db, "conv.feedback", **values, polarity="like", text="x" * 2000)
    insert(db, "conv.feedback", **values, polarity="cleared")
    assert db.execute("SELECT count(*) FROM conv.feedback").fetchone() == (2,)
    with rejected(db, psycopg.errors.CheckViolation):
        insert(db, "conv.feedback", **values, polarity="dislike", text="x" * 2001)
    with rejected(db, psycopg.errors.ObjectNotInPrerequisiteState):
        db.execute("UPDATE conv.feedback SET polarity='dislike'")


def test_result_payload_and_row_limit(db, graph):
    with rejected(db, psycopg.errors.CheckViolation):
        result(db, graph, output=None)
    with rejected(db, psycopg.errors.CheckViolation):
        result(db, graph, row_count=50001)
    with rejected(db, psycopg.errors.CheckViolation):
        result(db, graph, handle="predictable")
    result(db, graph, row_count=50000)


def test_report_snapshot_cannot_be_rewritten(db, graph):
    g = graph
    test_report_pins_widget_version(db, g)
    for statement in (
        "UPDATE serve.report_item SET widget_version=2",
        "DELETE FROM serve.report_item",
        "UPDATE serve.report_version SET note='rewritten'",
    ):
        with rejected(db, psycopg.errors.ObjectNotInPrerequisiteState):
            db.execute(statement)


def test_run_and_message_cycle_can_be_inserted_atomically(db, graph):
    g = graph
    run_id, message_id = uuid4(), uuid4()
    db.execute("SET CONSTRAINTS ALL DEFERRED")
    insert(db, "conv.agent_run", id=run_id, workspace_id=g["ws"], conversation_id=g["conversation"],
           task_id=uuid4(), trigger_message_id=g["message"], final_message_id=message_id,
           client_request_id="atomic-final", status="completed", model_profile="synthetic",
           prompt_profile="evidence", budget_profile="standard", prompt_manifest_version="test", runtime_version="test")
    insert(db, "conv.message", id=message_id, workspace_id=g["ws"], conversation_id=g["conversation"],
           seq=2, role="assistant", agent_run_id=run_id)
    db.execute("SET CONSTRAINTS ALL IMMEDIATE")
    assert db.execute("SELECT final_message_id FROM conv.agent_run WHERE id=%s", (run_id,)).fetchone() == (message_id,)


def test_deferred_cross_group_keys_are_present_and_restrict_deletion(db):
    required = {
        ("ops.run", "conversation_id", "conv.conversation"),
        ("ops.run", "agent_run_id", "conv.agent_run"),
        ("ops.run_event", "conversation_id", "conv.conversation"),
        ("ops.model_call", "agent_run_id", "conv.agent_run"),
        ("ops.model_call", "tool_call_id", "conv.tool_call"),
        ("ops.model_call", "reading_id", "core.reading"),
        ("ops.spend_entry", "agent_run_id", "conv.agent_run"),
        ("acq.link_ref", "found_in_record_id", "core.record"),
        ("acq.fetch_request", "conversation_id", "conv.conversation"),
        ("serve.result_input", "input_record_id", "core.record"),
        ("serve.result_input", "decision_id", "review.decision"),
    }
    rows = db.execute("""
        SELECT c.conrelid::regclass::text,a.attname,c.confrelid::regclass::text
        FROM pg_constraint c JOIN pg_attribute a
          ON a.attrelid=c.conrelid AND a.attnum=ANY(c.conkey)
        WHERE c.contype='f' AND c.confdeltype='r'
    """).fetchall()
    assert required <= set(rows), required - set(rows)


@pytest.mark.parametrize("table", [
    "conv.conversation", "conv.message", "conv.agent_run", "conv.tool_call", "conv.feedback", "conv.case", "conv.signal",
    "serve.derived_result", "serve.result_input", "serve.widget", "serve.widget_version",
    "serve.report", "serve.report_version", "serve.report_item",
])
def test_mutation_statements_rejected_even_without_matching_rows(db, table):
    for statement in ("DELETE FROM {} WHERE false", "UPDATE {} SET workspace_id=workspace_id WHERE false"):
        with rejected(db, psycopg.errors.ObjectNotInPrerequisiteState):
            db.execute(sql.SQL(statement).format(sql.Identifier(*table.split("."))))


@pytest.mark.parametrize("table,columns", [
    ("result_input", ["workspace_id", "result_id", "output_row_key", "output_column", "input_record_id", "role"]),
    ("report_item", ["workspace_id", "report_id", "version", "item_key"]),
])
def test_leaf_tables_accept_workspace_scoped_references(db, table, columns):
    fields = sql.SQL(", ").join(map(sql.Identifier, columns))
    target = sql.Identifier("serve", table)
    db.execute(sql.SQL("CREATE TABLE public.dc_scoped_reference AS SELECT {} FROM {} WITH NO DATA").format(fields, target))
    db.execute(sql.SQL("ALTER TABLE public.dc_scoped_reference ADD FOREIGN KEY ({}) REFERENCES {} ({})").format(fields, target, fields))
