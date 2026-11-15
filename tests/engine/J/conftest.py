from pathlib import Path
import os
from uuid import uuid4

import psycopg
from psycopg.rows import dict_row
import pytest

from test_runner import jobs_api

ROOT = Path(__file__).resolve().parents[3]
DSN = os.environ.get('RAIL_J_TEST_DSN', 'postgresql://postgres@127.0.0.1:55415/railway_j')


@pytest.fixture(scope='session')
def foundation():
    jobs_api()  # Missing implementation is an assertion failure, before any database setup.
    with psycopg.connect(DSN, autocommit=True) as db:
        paths = [ROOT / 'db/migrations' / name for name in (
            '0001_extensions.sql', '0002_roles.sql', '0003_schemas.sql',
            '0004_app_tables.sql', '0005_ops_tables.sql', '0006_raw_acq_tables.sql', '0007_core_tables.sql')]
        if not all(p.exists() for p in paths):
            if db.execute("SELECT to_regclass('ops.processor')").fetchone()[0] is None:
                db.execute((ROOT / 'db/tests/J/foundation_standin.sql').read_text())
        else:
            for p in paths:
                db.execute(p.read_text())
        db.execute((ROOT / 'db/migrations/0021d_job_reference.sql').read_text())
        db.execute('CREATE TABLE IF NOT EXISTS j_test_effect(id uuid PRIMARY KEY)')


class Harness:
    def __init__(self, backend):
        self.backend = backend
        api = jobs_api()
        self.context = api.JobContext(workspace_id=uuid4(), request_id=uuid4())
        self.other_context = api.JobContext(workspace_id=uuid4(), request_id=uuid4())
        for ctx in (self.context, self.other_context):
            self.execute("INSERT INTO app.workspace(id,slug,name,kind) VALUES (%s,%s,'J synthetic test','test')", (ctx.workspace_id, str(ctx.workspace_id)))
        self.processor('test.work@1')

    def execute(self, sql, params=()):
        with psycopg.connect(DSN, autocommit=True, row_factory=dict_row) as db:
            cur = db.execute(sql, params)
            return cur.fetchall() if cur.description else []

    def scalar(self, sql, params=()):
        return next(iter(self.execute(sql, params)[0].values()))

    def row(self, run_id):
        return self.execute('SELECT * FROM ops.run WHERE id=%s', (run_id,))[0]

    def runner(self, **kwargs):
        return jobs_api().Jobs(DSN, backend=self.backend, **kwargs)

    def manifest(self, key, **overrides):
        return dict(processor_key=key, owner_role='test', lane='cpu', queue_key='cpu',
            priority_class='scheduled', max_attempts=2, retryable_errors=['http_429','lease_expired','parse_error'],
            backoff={'base_s':30, 'cap_s':3600}, timeout_s=300, heartbeat_s=30,
            idempotency_template='{key}', payload_schema={'type':'object','properties':{'key':{'type':'string'}},'required':['key'],'additionalProperties':False},
            result_schema={'type':'object','properties':{'value':{'type':'integer'}},'required':['value'],'additionalProperties':False},
            cost_class='none', model_role_label=None, concurrency_cap=None, network='none',
            event_fields=['value'], continuations=[], handler='test_handlers:echo',
            test_ref={'duplicate':'test_runner.py::test_duplicate_submit_no_second_effect','killed':'test_runner.py::test_killed_handler_no_half_publish'}) | overrides

    def processor(self, key, **overrides):
        self.runner().register(self.manifest(key, **overrides))

    def submit(self, key, processor_key='test.work@1', priority_class='scheduled', **kwargs):
        return self.runner().submit(processor_key, {'key':key}, priority_class, context=self.context, **kwargs)['run_id']

    def expire(self, run):
        self.execute("UPDATE ops.run SET lease_expires_at=now()-interval '1 second' WHERE id=%s", (run,))

    def host(self, host, burst, max_concurrent):
        self.execute('INSERT INTO ops.host_budget(host_key,rate_per_min,burst,max_concurrent,tokens,refilled_at,running,consecutive_failures) VALUES (%s,0,%s,%s,%s,now(),0,0)', (host,burst,max_concurrent,burst))

    @staticmethod
    def no_room(role):
        return {'money_left':0, 'calls_left_today':0, 'state':'off'}

    @staticmethod
    def room(role):
        return {'money_left':1000000, 'calls_left_today':100, 'state':'normal'}


@pytest.fixture
def harness(foundation):
    backend = os.environ.get('RAIL_JOB_BACKEND', 'thin-ledger')
    api = jobs_api()
    api.Jobs(DSN, backend=backend).install_transport()
    with psycopg.connect(DSN, autocommit=True) as db:
        db.execute('TRUNCATE ops.run_event,ops.admin_action,ops.run,ops.job,ops.processor,ops.host_budget,app.workspace,j_test_effect CASCADE')
        if backend == 'pgqueuer':
            db.execute('TRUNCATE job_queue.pgqueuer,job_queue.pgqueuer_log')
    return Harness(backend)
