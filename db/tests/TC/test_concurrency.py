from concurrent.futures import ThreadPoolExecutor
from threading import Event
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from .conftest import Factory
from .test_occurrences import publish, repeat
from .test_manifests import body, context, register, rows, document


def test_json_publisher_uses_source_before_dataset_lock(committed_database):
    with psycopg.connect(**committed_database) as setup:
        f=Factory(setup); e,ev,data_sha=f.edition()
        from railway_engine.documents.publication.lineage import register_capture_inputs
        pin=register_capture_inputs(setup,f.input_store,source_id=f.source,sha=data_sha,processor_key=f.processor,processor_version='1',settings={'fixture':'TC-lock'},code_path=__file__)
        rd=f.reading(e)
    ready,finished=Event(),Event()
    def publisher():
        with psycopg.connect(**committed_database) as conn:
            ready.set()
            conn.execute('SELECT core.publish_reading_json(%s,%s::json)', (rd,Jsonb({'input_manifest_sha':pin,'observations':[f.obs(ev)]})))
            finished.set()
    with psycopg.connect(**dict(committed_database,autocommit=False)) as lock:
        lock.execute("SELECT pg_advisory_xact_lock(hashtextextended('capture:'||%s::text,0))", (f.source,))
        with ThreadPoolExecutor(max_workers=1) as pool:
            future=pool.submit(publisher)
            try:
                assert ready.wait(3)
                assert not finished.wait(.2), 'JSON publisher bypassed the source lock'
            finally:
                lock.commit()
                future.result(timeout=5)
    assert finished.is_set()


def test_u6_concurrent_repeated_fetch_and_registration(committed_database):
    with psycopg.connect(**committed_database) as setup:
        f=Factory(setup); edition,rd,cap=publish(f,'2026-01-01')
    def writer(_):
        with psycopg.connect(**dict(committed_database,autocommit=False)) as conn:
            local=Factory.__new__(Factory);local.__dict__=dict(f.__dict__,db=conn)
            fetch=repeat(local,cap)
            eid=local.edition(capture=(fetch,cap[1],cap[2]))[0]
            return fetch,eid
    with ThreadPoolExecutor(max_workers=4) as pool:
        results=list(pool.map(writer,range(4)))
    with psycopg.connect(**committed_database) as conn:
        assert {eid for fetch,eid in results}=={edition}
        assert conn.execute('SELECT count(*) FROM core.edition_capture WHERE edition_id=%s',(edition,)).fetchone()[0]==5


def test_late_commit_is_excluded_by_short_snapshot(committed_database):
    with psycopg.connect(**committed_database) as setup:
        f=Factory(setup); first=document(f); c=context(setup)
    with psycopg.connect(**dict(committed_database,autocommit=False)) as frozen:
        frozen.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        before=body(frozen,c)
        with psycopg.connect(**committed_database) as writer:
            local=Factory.__new__(Factory); local.__dict__=dict(f.__dict__,db=writer)
            second=document(local,'2026-01-02')
        assert body(frozen,c)==before
        sha=register(frozen,c,before)
    with psycopg.connect(**committed_database) as reader:
        assert rows(reader,c,sha,'passages',[second['passage_id']])==[]
        assert rows(reader,c,sha,'passages',[first['passage_id']])


def test_manifest_commit_after_expiry_rolls_back(committed_database):
    import pytest
    with psycopg.connect(**committed_database) as setup:
        c=context(setup)
    with psycopg.connect(**committed_database) as conn:
        with pytest.raises(psycopg.errors.QueryCanceled):
            with conn.transaction():
                conn.execute("SELECT set_config('rail.turn_expires_at','2000-01-01T00:00:00Z',true)")
                register(conn,c,body(conn,c))
        assert conn.execute('SELECT count(*) FROM serve.evidence_manifest WHERE task_id=%s',(c['task_id'],)).fetchone()[0]==0
