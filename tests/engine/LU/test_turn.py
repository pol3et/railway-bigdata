"""Native lookup turns use the planner and retain publisher missingness."""
import asyncio
import pytest
from tests.engine.BT.test_turn import turn
from tests.engine.RL.support import LocalPorts
from .fixtures import ScriptedLookup,cell,scoped
from .test_scope import REASON_LABELS


@pytest.mark.parametrize('geo,period,status',[('AT','2014','completed'),('HU','2011-Q4','completed'),
    ('AT','2010-Q1','refused'),('HU','2023','refused')])
def test_turn_native(db,ctx,runtime_db,geo,period,status):
    model=ScriptedLookup(geo=geo,period=period)
    events,ports=asyncio.run(turn(runtime_db,ctx,f'{geo} rail passenger kilometres {period}',model))
    assert events[-1]['data']['status']==status,events
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    if status=='completed':
        assert len(answer['widget_refs'])==1 and answer['answer_type']=='key_number'
        assert len(answer['claims'])==1 and answer['claims'][0]['relation']=='observed'
        assert model.calls==3
    else:
        assert not answer['claims'] and not answer['widget_refs']
        assert not any(e['type']=='data-widget' for e in events)
    assert 'analyze' not in [r[0] for r in db.execute('SELECT tool_name FROM conv.tool_call').fetchall()]


@pytest.mark.parametrize('reason',['suppressed','not_observed','not_applicable','not_covered','not_yet_published',
    'outside_span','not_known_at_date','source_failed','undefined_calculation','undefined_precision','below_coverage_floor','incomplete_period','partial'])
def test_turn_local_refusals(reason):
    from railway_engine.runtime.loop.publication import answer_projection
    plan,result=scoped(cell('4',flags=['partial']) if reason=='partial' else cell(None,reason=reason))
    answer,_=answer_projection(plan,[result],[],status='partial')
    assert not answer['claims'] and answer['coverage']
    expected_reason = 'incomplete_period' if reason == 'partial' else reason
    assert any(REASON_LABELS[expected_reason] in row['detail'] and row['gap']['missing_reason'] == expected_reason
               for row in answer['coverage'])


@pytest.mark.parametrize('failure,reason',[('provider','MODEL_UNAVAILABLE'),('usage','USAGE_UNKNOWN'),
    ('malformed','INVALID_MODEL_OUTPUT'),('scope','NO_PROGRESS:P-ENT-1'),('binding','NO_PROGRESS:P-ID-1, P-ENT-1')])
def test_turn_provider_and_attacks(db,ctx,runtime_db,failure,reason):
    model=ScriptedLookup(failure=failure)
    events,_=asyncio.run(turn(runtime_db,ctx,'AT rail passenger kilometres 2014',model))
    assert events[-1]['data']['finish_reason']==reason,events
    assert not any(e['type']=='data-widget' for e in events)
    if failure in ('usage','provider'):assert events[-1]['data']['spend_micros'] is None


@pytest.mark.parametrize('boundary',['cancel','timeout'])
def test_turn_stops_before_widget_commit(db,ctx,runtime_db,boundary):
    import time
    class Stopped(LocalPorts):
        async def record(self,context,seq,name,arguments):
            result=await super().record(context,seq,name,arguments)
            if name=='publish_statistics':
                if boundary=='cancel':self.cancel.set()
                else:self.deadline=time.monotonic()-1
            return result
    events,_=asyncio.run(turn(runtime_db,ctx,'AT rail passenger kilometres 2014',ScriptedLookup(),Stopped))
    assert events[-1]['data']['finish_reason']==('CANCELLED' if boundary=='cancel' else 'BUDGET_REACHED')
    assert not any(e['type']=='data-widget' for e in events)
    assert db.execute('SELECT count(*) FROM serve.widget_version').fetchone()[0]==0
