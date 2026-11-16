import asyncio
import pytest
from railway_engine.runtime import lifecycle


def test_reconciliation_reuses_bounded_worker_and_closes_on_shutdown(monkeypatch):
    opened=[];closed=[];calls=[]
    class Worker:
        process=object()
        def __init__(self,*args,**kwargs):opened.append(kwargs['deadline']);self.deadline=kwargs['deadline']
        def __enter__(self):return self
        def __exit__(self,*args):closed.append(True)
        def call(self,operation,payload):calls.append(operation)
        def close(self):pass
    class Store:
        def config(self):return {}
    async def sleep(seconds):
        if len(calls)==3:raise asyncio.CancelledError()
    monkeypatch.setattr(lifecycle,'BoundedIO',Worker)
    monkeypatch.setattr(lifecycle.asyncio,'sleep',sleep)
    with pytest.raises(asyncio.CancelledError):asyncio.run(lifecycle.reconcile_loop(Store()))
    assert calls==['reconcile']*3
    assert len(opened)==1 and len(closed)==1


def test_transient_heartbeat_lock_does_not_cancel_a_live_lease(monkeypatch):
    cancel=asyncio.Event();attempts=[]
    class Worker:
        def call(self,operation,payload):
            attempts.append(operation)
            if len(attempts)==1:return None
            return True
        def close(self):pass
    async def sleep(seconds):
        if len(attempts)==2:raise asyncio.CancelledError()
    monkeypatch.setattr(lifecycle.asyncio,'sleep',sleep)
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(lifecycle.heartbeat_loop(Worker(),{},'token',cancel,last_alive=lifecycle.time.monotonic()))
    assert attempts==['heartbeat']*2
    assert not cancel.is_set()


def test_store_marks_a_bounded_row_lock_as_inconclusive(monkeypatch):
    import psycopg
    from railway_engine.api.stream.store import Store
    store=Store('unused','unused','workspace','user')
    def locked(*args,**kwargs):raise psycopg.errors.LockNotAvailable('synthetic lock')
    monkeypatch.setattr(store,'call',locked)
    assert store.heartbeat({},'token') is None


@pytest.mark.parametrize('reply,age',[(False,0),(None,20)])
def test_heartbeat_stops_on_a_revoked_or_expired_lease(monkeypatch,reply,age):
    cancel=asyncio.Event()
    class Worker:
        def call(self,*args):return reply
        def close(self):pass
    async def sleep(seconds):pass
    monkeypatch.setattr(lifecycle.asyncio,'sleep',sleep)
    asyncio.run(lifecycle.heartbeat_loop(Worker(),{},'token',cancel,last_alive=lifecycle.time.monotonic()-age))
    assert cancel.is_set()
