"""Lane T uses real DA/DB/DC migrations and an isolated disposable database."""
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4
import hashlib

import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
import pytest

ROOT = Path(__file__).resolve().parents[3]
# Test-only prefix until C/P's manifest runner is integrated. Never glob migrations.
MIGRATIONS = (
    '0001_extensions.sql', '0002_roles.sql', '0003_schemas.sql', '0004_app.sql',
    '0005_ops.sql', '0006_raw_acq.sql', '0007_core_tables.sql', '0008_stats.sql',
    '0009_entities_facts.sql', '0010_documents.sql', '0011_catalogue.sql',
    '0012_review.sql', '0013_evaluation.sql', '0014_conversation.sql',
    '0015_serving.sql', '0016_cross_keys.sql',
    '0017a_time.sql', '0018a_canonical_writes.sql',
)

@pytest.fixture(scope='session')
def database():
    options = dict(host='127.0.0.1', port=55420, user='postgres', autocommit=True)
    name = 't_test_' + uuid4().hex
    with psycopg.connect(dbname='postgres', **options) as admin:
        admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
        try:
            with psycopg.connect(dbname=name, **options) as conn:
                for filename in MIGRATIONS:
                    path = ROOT / 'db/migrations' / filename
                    assert path.is_file(), f'Missing migration: {filename}'
                    with conn.transaction():
                        conn.execute(path.read_text())
            yield dict(options, dbname=name)
        finally:
            admin.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))

@pytest.fixture
def db(database):
    with psycopg.connect(**dict(database, autocommit=False)) as conn:
        yield conn
        conn.rollback()

class Factory:
    def __init__(self, db):
        self.db = db
        self.source = self.scalar("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic T fixture','statistical') RETURNING id", (uuid4().hex,))
        self.dataset = self.scalar("INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain) VALUES (%s,'fixture','1','Synthetic','stats') RETURNING id", (self.source,))
        self.series = self.scalar("INSERT INTO stats.series(dataset_id,series_key,dimensions,unit_code) VALUES (%s,'A.FIXTURE', '{\"freq\":\"A\"}', 'UNIT') RETURNING id", (self.dataset,))
        self.processor = 't.fixture_' + uuid4().hex + '@1'
        db.execute("""INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,max_attempts,backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,cost_class,concurrency_cap,network,event_fields,handler,test_ref)
            VALUES (%s,'acq_writer','cpu','fixture','scheduled',1,'{}',60,10,'fixture','{}','{}','none',1,'none','{}','fixture:parse','db/tests/T')""", (self.processor,))

    def scalar(self, query, params=()):
        return self.db.execute(query, params).fetchone()[0]

    def capture(self, day='2026-01-01', *, outcome='new_bytes', prior=None, sha=None):
        sha = sha or hashlib.sha256(uuid4().bytes).hexdigest()
        self.db.execute("INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,durability) VALUES (%s,1,'application/json',%s,'publisher_response','original') ON CONFLICT DO NOTHING", (sha, f'sha256/{sha[:2]}/{sha[2:4]}/{sha}'))
        fetch = self.scalar("""INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,prior_fetch_id,captured_at)
            VALUES (%s,'fixture','https://example.invalid/fixture','{}','manual','http',%s,%s,%s,%s) RETURNING id""", (self.source,outcome,sha,prior,day))
        evidence = self.scalar("""INSERT INTO raw.evidence(artifact_sha,selector_type,selector,selector_digest,retention,display,strength)
            VALUES (%s,'json_pointer','{"pointer":"/"}',%s,'original_bytes','full','native_verified') ON CONFLICT (artifact_sha,selector_digest) DO NOTHING RETURNING id""", (sha,'1'*64)) if not prior else self.scalar('SELECT id FROM raw.evidence WHERE artifact_sha=%s', (sha,))
        return fetch, evidence, sha

    def edition(self, day='2026-01-01', *, complete='partial', scope=None, basis='captured', publisher=None, capture=None):
        fetch, evidence, sha = capture or self.capture(day)
        payload = dict(dataset_id=str(self.dataset), edition_key=sha, first_fetch_id=str(fetch), captured_basis=basis, completeness=complete,
                       scope=scope if scope is not None else {}, publisher_released_at=publisher)
        if basis != 'captured':
            payload['captured_at'] = day
        edition = self.scalar('SELECT core.register_edition(%s)', (Jsonb(payload),))
        return edition, evidence, sha

    def reading(self, edition, version='1', role='primary'):
        return self.scalar('SELECT core.start_reading(%s,%s,%s,%s,%s)', (edition,self.processor,version,'0'*64,role))

    def obs(self, evidence, value='100', period='2023', **kw):
        return dict(series_id=str(self.series), period_key=period, evidence_id=str(evidence), value_num=value, value_raw=value, value_status='observed', **kw)

    def publish(self, reading, **rows):
        return self.scalar('SELECT (core.publish_reading(%s,%s)).published_at', (reading,Jsonb(rows)))

    def at(self, source='infinity', system='infinity', basis='captured'):
        return self.db.execute('SELECT record_id,value_num,value_raw,known_from,known_from_basis,evidence_id FROM stats.observations_at(%s,%s,%s,%s)', ([self.series],source,system,basis)).fetchall()

@pytest.fixture
def f(db):
    return Factory(db)

@pytest.fixture
def committed_database(database):
    """Separate database for tests that must commit or terminate a connection."""
    name='t_committed_'+uuid4().hex
    with psycopg.connect(**dict(database,dbname='postgres')) as admin:
        admin.execute(sql.SQL('CREATE DATABASE {} TEMPLATE {}').format(sql.Identifier(name),sql.Identifier(database['dbname'])))
        try:
            yield dict(database,dbname=name)
        finally:
            admin.execute(sql.SQL('DROP DATABASE {} WITH (FORCE)').format(sql.Identifier(name)))
