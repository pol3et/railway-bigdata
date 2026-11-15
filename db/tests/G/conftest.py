"""Disposable real provider migrations; synthetic records only."""
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest

ROOT = Path(__file__).resolve().parents[3]
PREFIX = (
    "0001_extensions.sql", "0002_roles.sql", "0003_schemas.sql",
    "0004_app.sql", "0005_ops.sql", "0006_raw_acq.sql", "0007_core_tables.sql",
    "0008_stats.sql", "0009_entities_facts.sql", "0010_documents.sql",
    "0011_catalogue.sql", "0012_review.sql", "0013_evaluation.sql",
    "0014_conversation.sql", "0015_serving.sql", "0016_cross_keys.sql",
    "0018c_model_ledger.sql", "0021c_model_reference.sql",
)

@pytest.fixture
def database():
    options = dict(host="127.0.0.1", port=55423, user="postgres", autocommit=True)
    name = "g_" + uuid4().hex
    with psycopg.connect(dbname="postgres", **options) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        try:
            with psycopg.connect(dbname=name, **options) as conn:
                for filename in PREFIX:
                    path = ROOT / "db/migrations" / filename
                    assert path.is_file(), f"Missing implementation: {filename}"
                    conn.execute(path.read_text())
                # R is required for final acceptance, but not for the initial RED.
                storage = ROOT / "db/migrations/0018e_storage_register.sql"
                if storage.exists():
                    conn.execute(storage.read_text())
                conn.execute("""INSERT INTO ops.processor
                    (processor_key,owner_role,lane,queue_key,priority_class,max_attempts,
                    backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,
                    result_schema,cost_class,concurrency_cap,network,event_fields,handler,test_ref)
                    VALUES ('test.g@1','test','model','batch.prelabel','scheduled',1,
                    '{}',30,5,'test','{}','{}','none',1,'none','{}','test:g','G')""")
                conn.execute("""INSERT INTO ops.rate_card
                    (provider_profile,model_id,version,input_micro_usd_per_million,
                    cached_micro_usd_per_million,cache_write_micro_usd_per_million,
                    output_micro_usd_per_million,source_note,valid_from)
                    VALUES ('hosted','synthetic','test',1000000,100000,2000000,3000000,
                    'SYNTHETIC test prices; not a published rate','2026-01-01'),
                    ('course','synthetic','test',0,0,0,0,'SYNTHETIC explicit unbilled test','2026-01-01')""")
            yield dict(options, dbname=name)
        finally:
            admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))

@pytest.fixture
def db(database):
    with psycopg.connect(**database) as conn:
        yield conn

@pytest.fixture
def request_factory(db):
    def make(**changes):
        workspace = db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0]
        run_id = db.execute("""INSERT INTO ops.run
            (processor_key,workspace_id,trigger,requested_by_kind,lane,queue_key,
            priority,idempotency_key,payload,max_attempts)
            VALUES ('test.g@1',%s,'manual','system','model','batch.prelabel',50,%s,'{}',1)
            RETURNING id""", (workspace, str(uuid4()))).fetchone()[0]
        return dict(workspace_id=str(workspace), role='eval.case', profile='hosted',
                    provider='synthetic', model_id='synthetic', prompt_version='test',
                    input_digest=uuid4().hex * 2, prefix_hash='b'*64,
                    role_setting_version='2026-11-15.1', capability_record_sha=None,
                    run_ref={'kind':'job','run_id':str(run_id),'step':'test'},
                    priority='batch', input_bound=100, max_output_tokens=100,
                    attempt_no=1, retry_reason=None, **changes)
    return make
