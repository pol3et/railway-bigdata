"""Real migrated database and public publisher fixtures; no production stand-ins."""
import importlib.util
from pathlib import Path
import sys
from uuid import uuid4

import psycopg
import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from infra.containers.test_support import migrated_test_database
from railway_engine.db.serving import ServingStore


@pytest.fixture
def db(tmp_path):
    with migrated_test_database(None, "postgresql://postgres@127.0.0.1:55430/postgres") as url:
        with psycopg.connect(url, autocommit=True) as conn:
            spec = importlib.util.spec_from_file_location("te_k_fixtures", ROOT / "db/tests/K/helpers.py")
            helpers = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(helpers)
            helpers.publish_sources(conn, tmp_path)
            from railway_engine.catalogue.reference import accept_reference
            accept_reference(conn, **helpers.actor(conn))
            yield conn


@pytest.fixture
def ctx(db):
    now = db.execute("SELECT clock_timestamp()").fetchone()[0].isoformat().replace("+00:00", "Z")
    ctx = dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
               user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]),
               conversation_id=None, agent_run_id=None, task_id=None, turn_id=None,
               tool_call_id=None, idempotency_key=str(uuid4()), origin="chat", base_version=None,
               task=None, source_asof=now, system_asof=now)
    store = ServingStore(db)
    ctx["conversation_id"] = str(store.create_conversation(ctx, "TE fixture"))
    ctx["task_id"] = ctx["turn_id"] = str(uuid4())
    message = store.append_user_message(ctx, dict(role="user", parts=[], client_request_id=str(uuid4())))
    run = store.start_run(ctx, dict(trigger_message_id=message["id"], client_request_id=str(uuid4()),
        model_profile="synthetic", prompt_profile="evidence", budget_profile="standard",
        prompt_manifest_version="1", runtime_version="test"))
    ctx["agent_run_id"] = run["id"]
    call = store.record_tool_call(ctx, dict(seq=1, attempt_no=1, mcp_server="rail-evidence",
        tool_name="snapshot", contract_version="1", args={}, allowed=True, status="ok"))
    ctx["tool_call_id"] = call["id"]
    return ctx
