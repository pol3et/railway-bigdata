"""Disposable real provider migrations; synthetic records only."""
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg import sql
import pytest

ROOT = Path(__file__).resolve().parents[3]
from infra.containers.test_support import migrated_test_database
from psycopg.conninfo import conninfo_to_dict

@pytest.fixture
def database():
    # Inventory assertions follow the complete integrated migration manifest.
    with migrated_test_database(None, 'postgresql://postgres@127.0.0.1:55423/postgres') as url:
        options = dict(conninfo_to_dict(url), autocommit=True)
        with psycopg.connect(**options) as conn:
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
        yield options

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
                    role_setting_version=db.execute("SELECT ops.model_config()->>'version'").fetchone()[0], capability_record_sha=None,
                    run_ref={'kind':'job','run_id':str(run_id),'step':'test'},
                    priority='batch', input_bound=100, max_output_tokens=100,
                    attempt_no=1, retry_reason=None, **changes)
    return make
