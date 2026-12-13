"""Recorded QA014/016/046/056/057 shapes, with synthetic held data."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from uuid import uuid4

from psycopg.types.json import Jsonb
import pytest

from railway_engine.api.stream.store import Store
from railway_engine.ask.wire import encode_ask
from railway_engine.runtime.loop.gap_offers import build_gap_offers
from railway_engine.runtime.loop.gaps import gap_coverage
from .test_gap_offers import fixture
from . import test_planner_runtime as harness


def test_single_missing_year_offers_earlier_common_history_and_separate_source():
    p, data, context, compile_value = fixture()
    value = p.ask
    value['period'] = {'from':'2015','to':'2015','origin':{'heard':'2015'}}
    context['question'] += ' in 2015'
    p = asyncio.run(compile_value(value, context)).pipeline
    offers = asyncio.run(build_gap_offers(p, data, gap_coverage(p, []), context, compile_value))
    assert {o['gap']['kind'] for o in offers} == {'separate_source', 'common_interval'}
    common = next(o for o in offers if o['gap']['kind']=='common_interval')
    assert common['patch']['period']['to']=='2014'
    assert '2014' in common['label']
    assert common['stored']['proof'][0]['observed_cells'] > 0


def test_question_stage_retains_checked_gap_recovery_and_click_executes_without_model(db,ctx):
    p, _, context, _ = fixture()
    value = p.ask
    value['period']['to'] = '2015'
    value['not_applied'] = [{'why':'unsupported_operation','text':'percentage changes'}]
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()),title='QA056 recovery'))
    events, _, _, _ = asyncio.run(harness.run_request(db,stream,
        harness.text_request(boot,context['question']),harness.plan_calls(value)))
    assert events[-1]['data']['status']=='needs_input'
    choices = [o for e in events if e['type']=='data-suggestions' for o in e['data']['items']]
    common = next(o for o in choices if '2010' in o['label'] and '2014' in o['label'])
    child, _, ports, observation = asyncio.run(harness.run_request(db,stream,
        boot|dict(client_request_id=str(uuid4()),message=None,selection=[],answer_to=None,action=common['action'])))
    assert child[-1]['data']['status']=='completed',child[-1]
    assert ports.model_calls==0
    assert {c['period'] for c in observation['cells']}=={str(y) for y in range(2010,2015)}


@pytest.mark.parametrize('lookup_at',['plan','route'])
def test_unheld_country_keeps_typed_missing_source_offer(db,ctx,monkeypatch,lookup_at):
    policy = json.loads((Path(__file__).resolve().parents[3]/'config/roles.yaml').read_text())['external_search']
    policy['campaign_id']='unheld-test-'+uuid4().hex
    db.execute('SELECT ops.web_policy_set(%s,%s)',(Jsonb(ctx),Jsonb(policy)))
    value = harness.planned_ask()
    value.update(geos=[{'id':'AT','from':{'heard':'Austria'}}],steps=[],outputs=[{'show':'series'}],
        not_applied=[{'why':'territory_not_held','text':'Russia'}])
    question = 'rail passenger kilometres Russia and Austria 2010-2014'
    calls = harness.plan_calls(value)
    calls[0]['arguments'] = {'lookups':[{'text':'Russia','kind':'geo'},{'text':'Austria','kind':'geo'}]}
    if lookup_at=='route':
        from . import routing_support
        original = routing_support.routed_ports
        lookups = calls.pop(0)['arguments']['lookups']
        def routed(ports,*args,**kwargs):
            original(ports,*args,**kwargs)
            complete = ports.complete
            async def route_reply(*args,**kwargs):
                reply = await complete(*args,**kwargs)
                if kwargs.get('phase')=='route':
                    reply['tool_call']['arguments']['lookups']=lookups
                return reply
            ports.complete=route_reply
            return ports
        monkeypatch.setattr(routing_support,'routed_ports',routed)
    stream = Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()),title='QA016 source recovery'))
    events, _, _, _ = asyncio.run(harness.run_request(db,stream,harness.text_request(boot,question),calls))
    answer = next(e['data'] for e in events if e['type']=='data-answer')
    gap = next(o for o in answer['gap_offers']['items'] if o['metadata']['kind']=='web_discovery')
    assert gap['metadata']['geos']==['RU']
    assert gap['action'] is None and gap['web_offer_id']
    assert 'Russia' in gap['metadata']['label']
    assert db.execute('SELECT count(*) FROM ops.external_call').fetchone()[0]==0


def test_decline_historical_alternative_canonicalizes_only_typed_default_witnesses(db,ctx):
    value = harness.planned_ask()
    value.update(steps=[],outputs=[{'show':'series','source':0}],
        geos=[{'id':'AT','from':{'heard':'Austria'}}],
        period={'anchor':'latest','origin':{'default':'Latest covered period'}},
        frequency={'value':'A','origin':{'default':'Annual frequency'}})
    value['measures'][0]['from']={'heard':'rail passenger-km'}
    value['measures'][0]['scope']={'period':{'anchor':'latest','origin':{'default':'Latest covered range'}},
        'frequency':{'value':'A','origin':{'default':'Annual series'}}}
    stream = Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()),title='QA046 historical alternative'))
    calls = [dict(name='decline',arguments=dict(reason='Unsupported forecast',alternatives=[
        dict(label='Observed historical alternative',ask=encode_ask(value))]))]
    events, _, _, _ = asyncio.run(harness.run_request(db,stream,
        harness.text_request(boot,'Forecast Austria rail passenger-km in 2030'),calls,route='refusal'))
    assert events[-1]['data']['status']=='needs_input',events[-1]
    assert not any(e['type']=='data-widget' for e in events)
    choice = next(e['data']['options'][0] for e in events if e['type']=='data-question')
    child, _, ports, observation = asyncio.run(harness.run_request(db,stream,
        boot|dict(client_request_id=str(uuid4()),message=None,selection=[],answer_to=None,action=choice['action'])))
    assert child[-1]['data']['status']=='completed',child[-1]
    assert ports.model_calls==0
    assert all(c['period'] < '2030' for c in observation['cells'])


def test_named_eurostat_gap_keeps_ksh_separate_and_earlier_common_scope(db,ctx):
    from tests.engine.AP.test_statistics_ports import ports as real_ports
    catalogue = asyncio.run(real_ports(db).planning_context(ctx))
    primary = next(b for b in catalogue.catalogue['bindings'] if b['binding_key']=='eurostat.rail_pa_total.ths_pas')
    p, _, _, _ = fixture()
    value = p.ask
    value['period']={'from':'2015','to':'2015','origin':{'heard':'2015'}}
    value['publisher']={'id':primary['publisher_id'],'from':{'heard':'Eurostat'}}
    stream = Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()),title='QA057 explicit publisher'))
    events, _, _, _ = asyncio.run(harness.run_request(db,stream,
        harness.text_request(boot,'Eurostat passengers Hungary and Austria in 2015'),harness.plan_calls(value)))
    answer = next(e['data'] for e in events if e['type']=='data-answer')
    assert {o['metadata']['kind'] for o in answer['gap_offers']['items']}=={'separate_source','common_interval'}
    separate = next(o for o in answer['gap_offers']['items'] if o['metadata']['kind']=='separate_source')
    assert 'Interurban' in separate['metadata']['consequence']
    before=stream.snapshot(boot['report_id'])['widgets']
    child, child_ctx, ports, observation = asyncio.run(harness.run_request(db,stream,
        boot|dict(client_request_id=str(uuid4()),message=None,selection=[],answer_to=None,action=separate['action'])))
    harness.accept_saved_addition(db,stream,boot,before,child,child_ctx)
    assert ports.model_calls==0
    assert {c['unit'] for c in observation['cells']}=={'MIO_PAS'}
    assert {c['period'] for c in observation['cells']}=={'2015'}
