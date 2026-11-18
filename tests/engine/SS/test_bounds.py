"""Preparation bounds are inclusive; failures leave no admitted task."""
import asyncio
from datetime import UTC, datetime, timedelta
from threading import Event
import time
from uuid import uuid4
import psycopg
import pytest
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb
from tests.engine.SS.fixtures import read_spec,ask_value,freeze_planned,policy,trusted,question_for
from railway_engine.tools.evidence.scoped import read_statistics, routing_candidates
from .fixtures import QUESTION, expiry


def selector(db, ctx):
    slots = read_spec()
    return {k: getattr(slots, k) for k in ('metric_id','geos','period_from','period_to','frequency','publisher_id')}


@pytest.mark.parametrize('patch', [dict(period_from=2010), dict(publisher_id=123),
    dict(geos=['HU','HU']), dict(geos=[]), dict(extra='forged'), dict(metric_id='invented'),
    dict(geos=['XX']), dict(frequency=['A']), dict(period_to=None)])
def test_selector_fails_closed(db, ctx, patch):
    selected = selector(db, ctx) | patch
    with pytest.raises(psycopg.Error) as caught, db.transaction():
        db.execute('SELECT agent_v.statistics_snapshot_candidates(%s,%s)', (Jsonb(ctx),Jsonb(selected)))
    assert caught.value.sqlstate in ('22023','42501')


def test_inclusive_row_and_multibyte_bound(db):
    for length in (50000, 50001):
        if length == 50000:
            assert db.execute("SELECT jsonb_array_length(serve._statistics_bound(to_jsonb(array_fill(1,ARRAY[%s])),50000))", (length,)).fetchone()[0] == length
        else:
            with pytest.raises(psycopg.errors.ProgramLimitExceeded), db.transaction():
                db.execute("SELECT serve._statistics_bound(to_jsonb(array_fill(1,ARRAY[%s])),50000)", (length,))
    # JSON string quotes add two bytes. Exactly 8 MiB succeeds; two more refuse.
    assert db.execute("SELECT octet_length(serve._statistics_bound(to_jsonb(repeat('é',4194303)))::text)").fetchone()[0] == 8388608
    with pytest.raises(psycopg.errors.ProgramLimitExceeded), db.transaction():
        db.execute("SELECT serve._statistics_bound(to_jsonb(repeat('é',4194304)))")


def test_cancel_after_persist_still_rolls_back(db, ctx, monkeypatch):
    from railway_engine.tools.evidence import snapshot
    cancel = Event()
    original = snapshot._persist
    def persisted(*args, **kwargs):
        handle = original(*args, **kwargs)
        cancel.set()
        return handle
    monkeypatch.setattr(snapshot, '_persist', persisted)
    with pytest.raises(TimeoutError):
        freeze_planned(db,ctx,expires_at=expiry(),cancel=cancel)
    assert db.info.transaction_status == TransactionStatus.IDLE
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0] == 0
    assert db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0] == 0


def test_lock_timeout_rolls_back_and_maps_without_driver_text(db, ctx):
    from railway_engine.runtime.loop.ports import Ports, TurnFailure
    with psycopg.connect(db.info.dsn, autocommit=True) as blocker, blocker.transaction():
        blocker.execute("SELECT pg_advisory_xact_lock(hashtextextended('manifest:'||%s||%s||%s,0))",
                        (ctx['workspace_id'], ctx['conversation_id'],ctx['task_id']))
        ports = Ports(db,db,db,None,evidence_url='',workspace_url='',cancel=Event(),deadline=time.monotonic()+0.3)
        with pytest.raises(TurnFailure) as caught:
            asyncio.run(ports.compile_statistics(ctx,ask_value(),question=question_for(ask_value()),trusted_context=trusted(ask_value()),skill=policy()))
        assert caught.value.code == 'TIMEOUT'
        assert 'statement' not in str(caught.value) and 'SQL' not in str(caught.value)
    assert db.info.transaction_status == TransactionStatus.IDLE
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0] == 0


def test_new_binding_version_cannot_resurrect_old_metric(db, ctx):
    from tests.engine.TF.fixtures import context
    binding = db.execute("SELECT id FROM catalog.metric_binding WHERE binding_key='eurostat.rail_pa_total.mio_pkm' AND status='accepted'").fetchone()[0]
    # Retarget a later accepted binding version to the other accepted metric.
    db.execute("""INSERT INTO catalog.metric_binding
      SELECT (jsonb_populate_record(NULL::catalog.metric_binding,to_jsonb(b)||jsonb_build_object(
        'id',%s::uuid,'version',b.version+1,'recorded_at',clock_timestamp(),'metric_id',
        (SELECT id FROM catalog.metric WHERE metric_key='rail.passengers' AND status='accepted')))).*
      FROM catalog.metric_binding b WHERE b.id=%s""", (uuid4(),binding))
    fresh = context(db)
    slots = read_spec()
    result = read_statistics(db, fresh, slots)
    assert str(binding) not in result['manifest']['catalogue']['bindings']


def test_host_bound_refusal_explains_narrowing_without_database(monkeypatch):
    from railway_engine.calculations import CalculationError
    from railway_engine.ask import runtime as statistics_snapshot
    from railway_engine.runtime.loop.ports import Ports, TurnFailure
    def overflow(*args, **kwargs):
        raise CalculationError('ROW_LIMIT_EXCEEDED','Frozen evidence exceeds the metadata bound.')
    monkeypatch.setattr(statistics_snapshot,'compile_statistics',overflow)
    async def catalogue(self,ctx):return None
    monkeypatch.setattr(Ports,'planning_context',catalogue)
    ports=Ports(None,None,None,None,evidence_url='',workspace_url='',cancel=Event(),deadline=time.monotonic()+30)
    with pytest.raises(TurnFailure) as caught:
        asyncio.run(ports.compile_statistics({},ask_value(),question=QUESTION,trusted_context=trusted(ask_value()),skill=policy()))
    assert caught.value.code=='ROW_LIMIT_EXCEEDED'
    assert 'narrow' in str(caught.value).lower()
