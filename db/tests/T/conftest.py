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
from infra.containers.test_support import migrated_test_database
from psycopg.conninfo import conninfo_to_dict

OWNERS = {"DA", "DB", "DC", "T", "S", "G", "R", "J"}

@pytest.fixture(scope='session')
def database():
    with migrated_test_database(OWNERS, 'postgresql://postgres@127.0.0.1:55420/postgres') as url:
        options = dict(conninfo_to_dict(url), autocommit=True)
        yield options

@pytest.fixture
def db(database):
    with psycopg.connect(**dict(database, autocommit=False)) as conn:
        yield conn
        conn.rollback()

class Factory:
    def __init__(self, db):
        self.db = db
        self.input_store=None
        if db.execute("SELECT to_regclass('raw.manifest')").fetchone()[0] is not None:
            from railway_engine.storage import Storage
            from railway_engine.data_root import data_root, default_marker
            root=data_root()/"fixtures/T"/db.info.dbname
            assert Path(default_marker()).is_file()
            root.mkdir(parents=True,exist_ok=True)
            self.input_store=Storage(root,db)
        self.source = self.scalar("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic T fixture','statistical') RETURNING id", (uuid4().hex,))
        self.dataset = self.scalar("INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain) VALUES (%s,'fixture','1','Synthetic','stats') RETURNING id", (self.source,))
        self.series = self.scalar("INSERT INTO stats.series(dataset_id,series_key,dimensions,unit_code) VALUES (%s,'A.FIXTURE', '{\"freq\":\"A\"}', 'UNIT') RETURNING id", (self.dataset,))
        self.processor = 't.fixture_' + uuid4().hex + '@1'
        db.execute("""INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,max_attempts,backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,cost_class,concurrency_cap,network,event_fields,handler,test_ref)
            VALUES (%s,'acq_writer','cpu','fixture','scheduled',1,'{}',60,10,'fixture','{}','{}','none',1,'none','{}','fixture:parse','db/tests/T')""", (self.processor,))

    def scalar(self, query, params=()):
        return self.db.execute(query, params).fetchone()[0]

    def capture(self, day='2026-01-01', *, outcome='new_bytes', prior=None, sha=None):
        if self.input_store is not None and sha is None:
            from io import BytesIO
            sha=self.input_store.put(BytesIO(b"Synthetic T/TC capture "+uuid4().bytes),dict(source_id=str(self.source),artifact_class="publisher_response",durability="original",retention_class="original",run_id=None,media_type="application/json"))["sha256"]
        sha = sha or hashlib.sha256(uuid4().bytes).hexdigest()
        self.db.execute("INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,durability,source_id,retention_class) VALUES (%s,1,'application/json',%s,'publisher_response','original',%s,'original') ON CONFLICT DO NOTHING", (sha, f'sha256/{sha[:2]}/{sha[2:4]}/{sha}', self.source))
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

    def publication_rows(self, reading, **rows):
        """Retain prerequisites before a test switches role or opens a writer session."""
        if self.input_store is not None:
            from railway_engine.documents.publication.lineage import register_capture_inputs
            source,sha,processor,version=self.db.execute("SELECT ds.source_id,f.artifact_sha,r.processor_key,r.processor_version FROM core.reading r LEFT JOIN core.edition e ON e.id=r.edition_id LEFT JOIN core.dataset ds ON ds.id=e.dataset_id LEFT JOIN raw.fetch f ON f.id=e.first_fetch_id WHERE r.id=%s",(reading,)).fetchone()
            if source is None:
                source=self.source
                sha=self.scalar('SELECT artifact_sha FROM raw.fetch WHERE source_id=%s ORDER BY captured_at DESC,id DESC LIMIT 1',(source,))
            pin=register_capture_inputs(self.db,self.input_store,source_id=source,sha=sha,processor_key=processor,processor_version=version,settings={"fixture":"T/TC"},code_path=__file__)
            rows["input_manifest_sha"]=pin
        return rows

    def publish(self, reading, **rows):
        rows=self.publication_rows(reading,**rows)
        pin=rows.get('input_manifest_sha')
        role=self.scalar('SELECT role FROM core.reading WHERE id=%s',(reading,))
        stamp=self.scalar('SELECT (core.publish_reading(%s,%s)).published_at',(reading,Jsonb(rows)))
        if pin and role=='primary' and rows.get('documents'):
            from railway_engine.documents.publication.families import publish_rows
            for d in rows['documents']:
                parent=self.scalar('SELECT generation_manifest_sha FROM doc.document WHERE id=%s',(d['id'],))
                publish_rows(self.db,self.input_store,d['id'],reading,pin,rows,dict(families=['passages','tables'],pages=None,expected_manifest_sha=parent))
        return stamp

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
