"""Real sessions prove atomic visibility, killed-publication rollback and ordering."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event
import time

import psycopg
from psycopg.types.json import Jsonb
from .conftest import Factory


def test_uncommitted_publication_is_invisible_and_publishers_serialize(committed_database):
    with psycopg.connect(**committed_database) as observer:
        f=Factory(observer)
        e,ev,_=f.edition()
        r1,r2=f.reading(e),f.reading(e,'2')
        rows1=f.publication_rows(r1,observations=[f.obs(ev)])
        rows2=f.publication_rows(r2,observations=[f.obs(ev,'98')])
        published,release,second_connected=Event(),Event(),Event()
        second_pid=[]

        def first():
            with psycopg.connect(**dict(committed_database,autocommit=False)) as conn:
                stamp=conn.execute('SELECT (core.publish_reading(%s,%s)).published_at',
                                   (r1,Jsonb(rows1))).fetchone()[0]
                published.set()
                assert release.wait(10), 'observer did not release first transaction'
            return stamp

        def second():
            with psycopg.connect(**dict(committed_database,autocommit=False)) as conn:
                second_pid.append(conn.info.backend_pid)
                second_connected.set()
                return conn.execute('SELECT (core.publish_reading(%s,%s)).published_at',
                                    (r2,Jsonb(rows2))).fetchone()[0]

        with ThreadPoolExecutor(max_workers=2) as pool:
            a=pool.submit(first)
            try:
                assert published.wait(5)
                assert f.at()==[]
                assert f.scalar('SELECT status FROM core.reading WHERE id=%s',(r1,))=='running'
                b=pool.submit(second)
                assert second_connected.wait(5)
                deadline=time.monotonic()+5
                while time.monotonic()<deadline:
                    if f.scalar('SELECT cardinality(pg_blocking_pids(%s))',(second_pid[0],)):
                        break
                    time.sleep(.01)
                else:
                    raise AssertionError('second publisher did not wait for the dataset lock')
            finally:
                release.set()
            t1,t2=a.result(timeout=5),b.result(timeout=5)
        assert t2>t1
        assert f.at(system=t1)[0][1]==100
        assert f.at(system=t2)[0][1]==98
        assert f.scalar('SELECT count(*) FROM core.readings_at()')==1


def test_killed_publication_rolls_back_all_effects(committed_database):
    with psycopg.connect(**committed_database) as observer:
        f=Factory(observer)
        e,ev,_=f.edition()
        reading=f.reading(e)
        rows=f.publication_rows(reading,observations=[f.obs(ev)])
        writer=psycopg.connect(**dict(committed_database,autocommit=False))
        try:
            writer.execute('SELECT core.publish_reading(%s,%s)',(reading,Jsonb(rows)))
            assert f.at()==[]
            assert f.scalar('SELECT pg_terminate_backend(%s)',(writer.info.backend_pid,))
        finally:
            writer.close()
        # Locks release before retry. The retry proves no hidden partial rows
        # or status survived termination, and reuses the same reading identity.
        f.publish(reading,observations=[f.obs(ev)])
        assert f.at()[0][1]==100
        assert f.scalar('SELECT count(*) FROM core.record')==1
        assert f.scalar('SELECT count(*) FROM stats.edition_observation')==1
