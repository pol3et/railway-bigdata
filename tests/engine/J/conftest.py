import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg.conninfo import make_conninfo
from railway_engine.models.gateway import Gateway
from railway_engine.models.ledger import PostgresLedger
from railway_engine.models.settings import load_settings, Profile
from test_runner import jobs_api
from infra.containers.test_support import migrated_test_database

ROOT = Path(__file__).resolve().parents[3]
DSN = os.environ.get(
    "RAIL_J_TEST_DSN", "postgresql://postgres@127.0.0.1:55415/railway_j"
)


@pytest.fixture(scope="session")
def foundation():
    global DSN
    jobs_api()
    with migrated_test_database({"DA", "DB", "DC", "T", "S", "G", "R", "J"}, DSN) as url:
        DSN = url
        with psycopg.connect(DSN, autocommit=True) as db:
            db.execute("CREATE TABLE j_test_effect(id uuid PRIMARY KEY)")
        yield


class Harness:
    def __init__(self, backend):
        self.backend = backend
        api = jobs_api()
        self.context = api.JobContext(workspace_id=uuid4(), request_id=uuid4())
        self.other_context = api.JobContext(workspace_id=uuid4(), request_id=uuid4())
        for ctx in (self.context, self.other_context):
            self.execute(
                "INSERT INTO app.workspace(id,slug,name,kind) VALUES (%s,%s,'J synthetic test','test')",
                (ctx.workspace_id, "j_" + ctx.workspace_id.hex),
            )
        self.processor("test.work@1")
        settings = load_settings()
        self.execute("""INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,
            request_id,params,result) VALUES (%s,'set_policy','model_policy','gateway',%s,%s,'{}')""",
            (self.context.workspace_id, uuid4(), Jsonb(settings.data)))
        # The real gateway/ledger use S's job_runner admission grant. No provider call.
        self.gateway = Gateway(PostgresLedger(make_conninfo(DSN, options='-c role=job_runner')),
            None, settings, Profile('hosted','synthetic','synthetic',None),
            workspace_id=self.context.workspace_id, source_id=None)
        self.rate = self.scalar("""INSERT INTO ops.rate_card(provider_profile,model_id,version,
            input_micro_usd_per_million,cached_micro_usd_per_million,cache_write_micro_usd_per_million,
            output_micro_usd_per_million,source_note,valid_from)
            VALUES ('hosted','synthetic','J-test',1,1,1,1,'SYNTHETIC J budget fixture',now()) RETURNING id""")


    def execute(self, sql, params=()):
        with psycopg.connect(DSN, autocommit=True, row_factory=dict_row) as db:
            cur = db.execute(sql, params)
            return cur.fetchall() if cur.description else []

    def scalar(self, sql, params=()):
        return next(iter(self.execute(sql, params)[0].values()))

    def row(self, run_id):
        return self.execute("SELECT * FROM ops.run WHERE id=%s", (run_id,))[0]

    def runner(self, **kwargs):
        return jobs_api().Jobs(DSN, backend=self.backend, **kwargs)

    def manifest(self, key, **overrides):
        manifest = {
            "processor_key": key,
            "owner_role": "test",
            "lane": "cpu",
            "queue_key": "cpu",
            "priority_class": "scheduled",
            "max_attempts": 2,
            "retryable_errors": ["http_429", "lease_expired", "parse_error"],
            "backoff": {"base_s": 30, "cap_s": 3600},
            "timeout_s": 300,
            "heartbeat_s": 30,
            "idempotency_template": "{key}",
            "payload_schema": {
                "type": "object",
                "properties": {"key": {"type": "string"}},
                "required": ["key"],
                "additionalProperties": False,
            },
            "result_schema": {
                "type": "object",
                "properties": {"value": {"type": "integer"}},
                "required": ["value"],
                "additionalProperties": False,
            },
            "cost_class": "none",
            "model_role_label": None,
            "concurrency_cap": None,
            "network": "none",
            "event_fields": ["value"],
            "continuations": [],
            "handler": "test_handlers:echo",
            "test_ref": {
                "duplicate": "test_runner.py::test_duplicate_submit_no_second_effect",
                "killed": "test_runner.py::test_killed_handler_no_half_publish",
            },
        } | overrides
        if manifest["cost_class"] == "model":
            manifest["idempotency_template"] = (
                "{role_label}:{prompt_version}:{model_id}:{input_digest}:{key}"
            )
            for field in ("role_label", "prompt_version", "model_id", "input_digest"):
                manifest["payload_schema"]["properties"][field] = {"type": "string"}
                manifest["payload_schema"]["required"].append(field)
        return manifest

    def processor(self, key, **overrides):
        self.runner().register(self.manifest(key, **overrides))

    def submit(
        self, key, processor_key="test.work@1", priority_class="scheduled", **kwargs
    ):
        payload = {"key": key}
        processor = self.execute(
            "SELECT cost_class,model_role_label FROM ops.processor WHERE processor_key=%s",
            (processor_key,),
        )[0]
        if processor["cost_class"] == "model":
            payload.update(
                role_label=processor["model_role_label"],
                prompt_version="synthetic-v1",
                model_id="synthetic-model",
                input_digest="a" * 64,
            )
        return self.runner().submit(
            processor_key, payload, priority_class, context=self.context, **kwargs
        )["run_id"]

    def expire(self, run):
        self.execute(
            "UPDATE ops.run SET lease_expires_at=now()-interval '1 second' WHERE id=%s",
            (run,),
        )

    def host(self, host, burst, max_concurrent):
        self.execute(
            "INSERT INTO ops.host_budget(host_key,rate_per_min,burst,max_concurrent,tokens,refilled_at,running,consecutive_failures) VALUES (%s,0.001,%s,%s,%s,now(),0,0)",
            (host, max(1, burst), max_concurrent, burst),
        )

    def exhaust_budget(self):
        self.execute("""INSERT INTO ops.spend_entry(workspace_id,kind,allowance,role_label,
            amount_micro_usd,rate_card_id) VALUES (%s,'reservation','pipeline','judge',5000000,%s)""",
            (self.context.workspace_id, self.rate))
        assert self.gateway.room_left('judge')['state'] == 'off'

    def release_budget(self):
        self.execute("""INSERT INTO ops.spend_entry(workspace_id,kind,allowance,role_label,
            amount_micro_usd,rate_card_id) VALUES (%s,'release','pipeline','judge',-5000000,%s)""",
            (self.context.workspace_id, self.rate))
        assert self.gateway.room_left('judge')['money_left'] == 5000000


@pytest.fixture
def harness(foundation):
    backend = os.environ.get("RAIL_JOB_BACKEND", "thin-ledger")
    api = jobs_api()
    api.Jobs(DSN, backend=backend).install_transport()
    with psycopg.connect(DSN, autocommit=True) as db:
        db.execute("SET session_replication_role=replica")
        db.execute(
            "TRUNCATE ops.rate_card,ops.run_event,ops.admin_action,ops.run,ops.job,ops.processor,ops.host_budget,app.workspace,j_test_effect CASCADE"
        )
        db.execute("SET session_replication_role=origin")
        if backend == "pgqueuer":
            db.execute("TRUNCATE job_queue.pgqueuer,job_queue.pgqueuer_log")
    return Harness(backend)
