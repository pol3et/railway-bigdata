import multiprocessing
import threading
import time

import pytest


def blocked_worker(channel, death, deadline):
    # Real spawned process, no live connection inherited from the parent.
    from railway_engine.models.bounded_io import watch_parent
    watch_parent(death)
    time.sleep(60)


def test_blocked_io_is_killed_and_reaped(monkeypatch):
    from railway_engine.models import bounded_io
    monkeypatch.setattr(bounded_io, '_worker', blocked_worker)
    deadline = time.monotonic() + .7
    with pytest.raises(TimeoutError):
        with bounded_io.BoundedIO('model', {}, deadline=deadline, cancel=None) as worker:
            worker.call('finish', {})
    assert time.monotonic() <= deadline + .25
    assert not [p for p in multiprocessing.active_children() if p.name.startswith('rail-io')]


def test_cancellation_kills_inflight_io(monkeypatch):
    from railway_engine.models import bounded_io
    monkeypatch.setattr(bounded_io, '_worker', blocked_worker)
    cancel = threading.Event()
    timer = threading.Timer(.25, cancel.set)
    timer.start()
    start = time.monotonic()
    try:
        with pytest.raises(TimeoutError):
            with bounded_io.BoundedIO('lifecycle', {}, deadline=start+5, cancel=cancel) as worker:
                worker.call('reconcile', {})
    finally:
        timer.join()
    assert time.monotonic()-start < .8
    assert not [p for p in multiprocessing.active_children() if p.name.startswith('rail-io')]


def test_expired_deadline_never_spawns():
    from railway_engine.models.bounded_io import BoundedIO
    with pytest.raises(TimeoutError):
        BoundedIO('model', {}, deadline=time.monotonic()-1, cancel=None)
    assert not [p for p in multiprocessing.active_children() if p.name.startswith('rail-io')]


def test_connection_configuration_respects_deadline_and_effective_role(db):
    from railway_engine.models.bounded_io import connection_config, connect
    with pytest.raises(TimeoutError):
        connection_config(db,deadline=time.monotonic()-1)
    with db.transaction():
        db.execute('SET LOCAL ROLE rail_agent_writer')
        config=connection_config(db,deadline=time.monotonic()+2)
        with connect(config,time.monotonic()+2) as copied:
            assert copied.execute('SELECT current_user').fetchone()==('rail_agent_writer',)


def test_oversized_envelope_refuses_before_io():
    from railway_engine.models.bounded_io import envelope
    with pytest.raises(ValueError, match='large'):
        envelope({'value': 'x'*(8*1024*1024)})


@pytest.fixture
def gateway(db, ctx, tmp_path):
    from railway_engine.models import Gateway, PostgresLedger, Profile, load_settings
    from railway_engine.storage import Storage
    db.execute("""INSERT INTO ops.rate_card(provider_profile,model_id,version,
        input_micro_usd_per_million,cached_micro_usd_per_million,cache_write_micro_usd_per_million,
        output_micro_usd_per_million,source_note,valid_from)
        VALUES ('hosted','br-test','test',1000000,100000,2000000,3000000,'Synthetic BR prices','2026-01-01')""")
    source=str(db.execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES ('br-model','Synthetic BR model','document') RETURNING id").fetchone()[0])
    marker=tmp_path/'README.md';marker.write_text('Synthetic drive')
    raw=tmp_path/'model-raw';raw.mkdir()
    calls=[]
    def transport(profile,payload,**bounds):
        calls.append(bounds)
        return dict(output='ok',usage=dict(input=100,cached=0,cache_write=0,output=10,reasoning=None),provider_request_id='br-receipt')
    obj=Gateway(PostgresLedger(db.info.dsn),Storage(raw,db,mount_marker=marker),load_settings(),
                Profile('hosted','synthetic','br-test','independent',capabilities=dict(tool_calling=True,named_tool_choice=True,concurrency=2,input_token_upper_bound=32768)),
                workspace_id=ctx['workspace_id'],source_id=source,transport=transport)
    return obj,dict(kind='agent',agent_run_id=ctx['agent_run_id'],step='1'),calls


def slow_storage_worker(channel, death, deadline):
    import os
    from railway_engine.models.bounded_io import _worker
    os.fsync=lambda fd: time.sleep(60)
    _worker(channel,death,deadline)


def test_gateway_default_has_one_deadline_and_receipt(db,gateway):
    obj,ref,calls=gateway
    result=obj.complete('analyst',[],None,None,None,ref,'interactive')
    assert result['cost']['settled']==130
    assert len(calls)==1 and calls[0]['deadline']>time.monotonic()
    assert db.execute("SELECT count(*) FROM ops.admin_action WHERE action='model_completion_staged'").fetchone()==(1,)


def test_resolved_step_is_fresh_and_explicit_replay_is_not_paid(db,gateway):
    obj,ref,calls=gateway
    first=obj.complete('analyst',[],None,None,None,ref,'interactive')
    second=obj.complete('analyst',[],None,None,None,ref,'interactive')
    assert first['attempt_id']!=second['attempt_id'] and len(calls)==2
    # Explicit replay remains opt-in and is independent from the CLI journal.
    first=obj.complete('analyst',[],None,None,None,ref | {'step':'replay'},'interactive',reuse=True)
    second=obj.complete('analyst',[],None,None,None,ref | {'step':'replay'},'interactive',reuse=True)
    assert second['reused_from']==first['attempt_id'] and len(calls)==3


def test_blocked_storage_retains_receipt_and_reservation(db,gateway,monkeypatch):
    from railway_engine.models import bounded_io
    obj,ref,calls=gateway
    obj.complete('analyst',[],None,None,None,ref,'interactive')
    monkeypatch.setattr(bounded_io,'_worker',slow_storage_worker)
    deadline=time.monotonic()+1.5
    with pytest.raises(TimeoutError) as error:
        obj.complete('analyst',[],None,None,None,ref | {'step':'2'},'interactive',deadline=deadline)
    assert time.monotonic()<=deadline+.25
    assert error.value.unresolved_attempt_id
    row=db.execute('SELECT receipt_sha,outstanding_reservation,state FROM admin.v_model_reconciliation WHERE attempt_id=%s',
                   (error.value.unresolved_attempt_id,)).fetchone()
    assert row[0] and row[1]>0
    assert len(calls)==2
    assert not [p for p in multiprocessing.active_children() if p.name.startswith('rail-io')]


def test_ledger_finish_itself_is_bounded(db,gateway):
    import psycopg
    obj,ref,_=gateway
    settled=obj.complete('analyst',[],None,None,None,ref,'interactive')
    with psycopg.connect(db.info.dsn,autocommit=True) as blocker:
        blocker.execute('SELECT pg_advisory_lock(718020001)')
        deadline=time.monotonic()+.8
        with pytest.raises(TimeoutError):
            obj.ledger.finish(settled['attempt_id'],{},deadline=deadline)
        assert time.monotonic()<=deadline+.25
    assert not [p for p in multiprocessing.active_children() if p.name.startswith('rail-io')]


def parent_with_worker(output, connection):
    from railway_engine.models.bounded_io import BoundedIO
    with BoundedIO('model',{'ledger':connection},deadline=time.monotonic()+30,cancel=None) as io:
        output.send(io.process.pid)
        io.call('finish',{'attempt':'00000000-0000-0000-0000-000000000001','result':{}})


def test_parent_sigkill_stops_blocked_worker(db):
    import os
    import signal
    import subprocess
    db.execute('SELECT pg_advisory_lock(718020001)')
    receiver,sender=multiprocessing.get_context('spawn').Pipe(duplex=False)
    parent=multiprocessing.get_context('spawn').Process(target=parent_with_worker,args=(sender,db.info.dsn))
    parent.start();sender.close()
    child=None
    try:
        assert receiver.poll(10)
        child=receiver.recv()
        os.kill(parent.pid,signal.SIGKILL);parent.join(2)
        until=time.monotonic()+2
        while time.monotonic()<until:
            from pathlib import Path
            if Path('/proc').is_dir():
                try: status=Path(f'/proc/{child}/stat').read_text().split(') ',1)[1][0]
                except FileNotFoundError: status=''
            else:
                status=subprocess.run(['ps','-o','stat=','-p',str(child)],capture_output=True,text=True).stdout.strip()
            if not status or status.startswith('Z'):
                break
            time.sleep(.02)
        else:
            pytest.fail('Orphan I/O worker survived parent death')
    finally:
        if parent.is_alive(): parent.kill();parent.join(2)
        receiver.close()
        db.execute('SELECT pg_advisory_unlock(718020001)')


def test_blocked_connect_is_bounded():
    import socket
    from railway_engine.models.bounded_io import BoundedIO
    with socket.socket() as listener:
        listener.bind(('127.0.0.1',0));listener.listen()
        deadline=time.monotonic()+.8
        with pytest.raises(TimeoutError):
            with BoundedIO('model',{'ledger':dict(host='127.0.0.1',port=listener.getsockname()[1],user='synthetic',dbname='synthetic')},deadline=deadline,cancel=None) as io:
                io.call('reserve',{'request':{}})
        assert time.monotonic()<=deadline+.25
    assert not [p for p in multiprocessing.active_children() if p.name.startswith('rail-io')]


def test_unknown_provider_failure_never_retries(db,gateway):
    from railway_engine.models import ModelUnavailable
    obj,ref,calls=gateway
    def failed(*args,**kwargs):
        calls.append(1)
        raise TimeoutError('Synthetic provider timeout')
    obj.transport=failed
    with pytest.raises(TimeoutError) as error:
        obj.complete('analyst',[],None,None,None,ref,'interactive')
    attempt=error.value.unresolved_attempt_id
    with pytest.raises(ModelUnavailable) as again:
        obj.complete('analyst',[{'role':'user','content':'fresh digest'}],None,None,None,ref,'interactive')
    assert again.value.unresolved_attempt_id==attempt and calls==[1]
    assert db.execute('SELECT usage_known,status FROM ops.model_call WHERE id=%s',(attempt,)).fetchone()==(False,'timeout')


def test_invalid_tool_with_known_usage_is_charged(db,gateway):
    obj,ref,_=gateway
    obj.transport=lambda *a,**kw:dict(tool_call=dict(name='unapproved',arguments={}),usage=dict(input=100,cached=0,cache_write=0,output=10,reasoning=None))
    with pytest.raises(ValueError,match='tool'):
        obj.complete('analyst',[],None,None,None,ref,'interactive')
    assert db.execute("SELECT status FROM ops.model_call WHERE agent_run_id=%s",(ref['agent_run_id'],)).fetchone()==('rejected',)
    assert db.execute("SELECT amount_micro_usd FROM ops.spend_entry WHERE agent_run_id=%s AND kind='settlement'",(ref['agent_run_id'],)).fetchone()==(130,)


def test_missing_drive_retains_attempt(db,gateway):
    obj,ref,_=gateway
    obj.complete('analyst',[],None,None,None,ref,'interactive')
    obj.storage.marker.unlink()
    with pytest.raises(RuntimeError) as error:
        obj.complete('analyst',[],None,None,None,ref | {'step':'missing-drive'},'interactive')
    assert error.value.unresolved_attempt_id
    assert db.execute('SELECT receipt_sha,outstanding_reservation FROM admin.v_model_reconciliation WHERE attempt_id=%s',
                      (error.value.unresolved_attempt_id,)).fetchone()[1]>0


def test_wire_response_limit_is_preserved(monkeypatch):
    from contextlib import asynccontextmanager
    from railway_engine.models.transport import HTTPTransport
    from railway_engine.models import Profile
    class Response:
        def raise_for_status(self):pass
        async def aiter_bytes(self):yield b'x'*4_000_001
    class Client:
        def __init__(self,**kw):pass
        async def __aenter__(self):return self
        async def __aexit__(self,*args):pass
        @asynccontextmanager
        async def stream(self,*args,**kwargs):yield Response()
    monkeypatch.setattr('railway_engine.models.transport.httpx.AsyncClient',Client)
    profile=Profile('hosted','synthetic','m',None,base_url='https://example.invalid',api_key='synthetic')
    with pytest.raises(ValueError,match='too large'):
        HTTPTransport()(profile,{},deadline=time.monotonic()+2)


def test_concurrent_shutdown_reaps_one_worker():
    from concurrent.futures import ThreadPoolExecutor
    from railway_engine.models.bounded_io import BoundedIO
    io=BoundedIO('model',{},deadline=time.monotonic()+5,cancel=None)
    barrier=threading.Barrier(2)
    def shutdown(_):
        barrier.wait()
        io.close()
    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(shutdown,range(2)))
    assert not [p for p in multiprocessing.active_children() if p.name.startswith('rail-io')]
