"""U10/U12/U14: scope precedes corpus collection and generation."""
import asyncio
from threading import Event
import pytest
from psycopg.pq import TransactionStatus
from railway_engine.runtime.routing.statistics import ScopeError
from tests.engine.BT.test_turn import turn
from tests.engine.RL.support import Scripted
from .fixtures import QUESTION, expiry


@pytest.mark.parametrize('question,reason', [('unrecognised request', 'REQUEST_SCOPE_UNRESOLVED'),
    (QUESTION.replace('Hungary', 'not Hungary'), 'REQUEST_SCOPE_AMBIGUOUS'),
    ('compare ' * 501, 'REQUEST_SCOPE_TOO_LARGE')])
def test_invalid_scope_never_enters_global_admission(db, ctx, question, reason):
    db.execute("""CREATE OR REPLACE FUNCTION serve._manifest_candidates(family text,source_asof timestamptz,system_asof timestamptz)
      RETURNS jsonb LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'GLOBAL ADMISSION'; END $$""")
    model = Scripted()
    events, _ = asyncio.run(turn(db, ctx, question, model=model))
    assert events[-1]['data']['finish_reason'] == reason
    assert model.calls == 0
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0] == 0
    assert db.info.transaction_status == TransactionStatus.IDLE


def test_cancelled_before_collection_rolls_back(db, ctx):
    from railway_engine.runtime.loop.statistics_snapshot import freeze_statistics
    cancel = Event(); cancel.set()
    with pytest.raises(TimeoutError):
        freeze_statistics(db, ctx, QUESTION, expires_at=expiry(), cancel=cancel)
    assert db.info.transaction_status == TransactionStatus.IDLE
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0] == 0


def test_scope_failure_rolls_back_before_persistence(db, ctx):
    from railway_engine.runtime.loop.statistics_snapshot import freeze_statistics
    with pytest.raises(ScopeError):
        freeze_statistics(db, ctx, '', expires_at=expiry())
    assert db.info.transaction_status == TransactionStatus.IDLE
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0] == 0


def test_normal_chart_and_partial_endpoint(db, ctx):
    events, _ = asyncio.run(turn(db, ctx, QUESTION))
    assert events[-1]['data']['status'] == 'completed', events[-1]
    assert sum(e['type'] == 'data-widget' for e in events) == 1
    assert db.info.transaction_status == TransactionStatus.IDLE


def test_database_disconnect_during_freeze_admits_nothing(db, ctx, monkeypatch):
    import psycopg
    from railway_engine.runtime.loop import statistics_snapshot
    dsn = db.info.dsn
    original = statistics_snapshot.read_statistics
    def disconnected(*args, **kwargs):
        db.close()
        return original(*args, **kwargs)
    monkeypatch.setattr(statistics_snapshot, 'read_statistics', disconnected)
    model = Scripted()
    events, _ = asyncio.run(turn(db, ctx, QUESTION, model=model))
    assert events[-1]['data']['finish_reason'] == 'TOOL_UNAVAILABLE'
    assert model.calls == 0 and not any(e['type'] == 'data-widget' for e in events)
    with psycopg.connect(dsn, autocommit=True) as check:
        assert check.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0] == 0


def test_saved_followup_freezes_without_global_catalogue(db, ctx):
    import time
    from railway_engine.api.stream.store import Store
    from railway_engine.runtime.loop.service import Loop
    from tests.engine.RL.support import LocalPorts
    from tests.engine.RL.test_explain_saved import save_report, request
    from db.tests.SS.test_registration import forbid_global_collectors

    class Freight(Scripted):
        def complete(self, *args, **kwargs):
            reply = super().complete(*args, **kwargs)
            call = reply['tool_call']
            if call['name'] == 'catalog_search':
                call['arguments']['query'] = 'freight tonnes'
            if call['name'] == 'stats_query':
                call['arguments'].update(metric_id='rail.freight_tonnes', geo=['HU'])
            return reply

    class ScopedOnly(LocalPorts):
        async def catalogue(self, ctx):
            raise AssertionError('Statistics follow-ups cannot load global catalogue data')

    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot, _ = asyncio.run(save_report(db, stream))
    req = request(boot, 'and for Hungary?')
    live = stream.admit(req)['context']
    forbid_global_collectors(db)
    async def run():
        ports = ScopedOnly(db, db, db, Freight(), evidence_url='', workspace_url='',
                           cancel=asyncio.Event(), deadline=time.monotonic()+60)
        return [e async for e in Loop(ports).run(live['workspace_id'], live['conversation_id'], req,
                    context=live, cancel=ports.cancel, deadline=ports.deadline)]
    events = asyncio.run(run())
    assert events[-1]['data']['status'] == 'completed', events
    scope = db.execute("SELECT args FROM conv.tool_call WHERE agent_run_id=%s AND tool_name='request_scope'",
                       (live['agent_run_id'],)).fetchone()[0]
    assert scope['geos'] == ['HU'] and scope['metric_id'] == 'rail.freight_tonnes'
    assert scope['binding_id'] == 'eurostat.rail_go_total.ths_t'
    assert (scope['period_from'], scope['period_to']) == ('2010', '2014')
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest WHERE agent_run_id=%s',
                      (live['agent_run_id'],)).fetchone()[0] == 1
