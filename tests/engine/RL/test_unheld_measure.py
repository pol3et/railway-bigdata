"""Recorded route, scripted semantic reading, real catalogue/cells/consent.

Only the original question/route are recorded live evidence. The two paraphrases
and the report_not_held readings are synthetic regression scripts, not an LLM eval.
"""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
from uuid import uuid4

from psycopg.types.json import Jsonb
import pytest

from railway_engine.api.stream.store import Store
from . import test_planner_runtime as harness

ROOT = Path(__file__).resolve().parents[3]
RECORDED = json.loads((ROOT/'tests/fixtures/RL/unheld-measure.json').read_text())


def reading(variant, metric_ids):
    return dict(measure='Rail network length', heard=variant['heard'], geo='AT',
        geo_heard=variant['geo_heard'], wants_explanation=True,
        reviewed_metric_ids=metric_ids, answerable_ask=None)


def recorded_route(monkeypatch):
    from . import routing_support
    original = routing_support.routed_ports
    def install(ports, skill_id, **kwargs):
        original(ports, skill_id, **kwargs)
        complete = ports.complete
        async def call(*args, **options):
            result = await complete(*args, **options)
            if options.get('phase') == 'route':
                result['tool_call']['arguments'] = deepcopy(RECORDED['route'])
            return result
        ports.complete = call
        return ports
    monkeypatch.setattr(routing_support, 'routed_ports', install)


def setup(db, ctx):
    from railway_engine.ask.runtime import planning_context
    from tests.engine.SS.fixtures import expiry
    cat = planning_context(db, ctx, expires_at=expiry()).catalogue
    ids = sorted(m['metric_key'] for m in cat['metrics'] if m['status']=='accepted')
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()), title='Not-held measure regression'))
    policy = json.loads((ROOT/'config/roles.yaml').read_text())['external_search']
    policy['campaign_id'] = 'unheld-test-'+uuid4().hex
    db.execute('SELECT ops.web_policy_set(%s,%s)', (Jsonb(ctx), Jsonb(policy)))
    return stream, boot, ids


@pytest.mark.parametrize('variant', RECORDED['variants'], ids=['recorded','network-length','railway-lines'])
def test_recorded_route_reports_not_held_and_persists_checked_choices(db, ctx, monkeypatch, variant):
    recorded_route(monkeypatch)
    stream, boot, ids = setup(db, ctx)
    calls = [dict(name='report_not_held', arguments=reading(variant, ids))]
    events, live, ports, obs = asyncio.run(harness.run_request(db, stream,
        harness.text_request(boot, variant['question']), calls,
        route='explain-change', second_choice='statistics'))
    assert events[-1]['data']['finish_reason']=='MEASURE_NOT_HELD', (events, obs['phases'])
    answer = next(e['data'] for e in events if e['type']=='data-answer')
    assert answer['answer_type']=='coverage' and answer['status']=='partial'
    assert answer['claims']==[] and not obs['cells']
    assert 'Rail network length' in answer['limitations'][0] and 'Austria' in answer['limitations'][0]
    assert 'not held' in answer['limitations'][0]
    assert any('cause' in line and 'statistics' in line for line in answer['limitations'])
    assert not any(e['type']=='data-widget' for e in events)
    held = [c for c in answer['coverage'] if c['state']=='covered']
    assert len(held)==2
    assert all(any(word in c['scope'].lower() for word in ('passenger','freight')) for c in held)
    assert all('Austria' in c['detail'] for c in held)
    assert {c['detail'].split(';')[0] for c in held}<={
        'Austria: annual, 2010–2023', 'Austria: annual, 2004–2025',
        'Austria: quarterly, 2004-Q1–2009-Q4'}
    assert not any('Hungary' in c['detail'] for c in held)
    assert len(ports.route_calls)==1  # Original route, bounded second choice; no rerouting.
    assert any(t['name']=='publish_statistics' and t['status']=='completed' for t in obs['tool_calls'])
    actions = [a for a in answer['next_actions'] if a['kind']=='search_web']
    assert len(actions)==1 and 'explanation' in actions[0]['label']
    offer = db.execute('SELECT statistics_gap, query FROM conv.web_offer WHERE offer_id=%s',
        (actions[0]['ref'],)).fetchone()
    assert offer[0]['version']=='statistics-gap-admission/2'
    assert offer[0]['geo']=='AT' and offer[0]['measure']=='Rail network length'
    assert 'rail.passengers' not in offer[1]['query']
    assert db.execute('SELECT count(*) FROM ops.external_call').fetchone()[0]==0
    journal = stream.read(live['agent_run_id'])['events']
    assert [row['event'] for row in journal]==events
    choices = next(e['data']['options'] for e in events if e['type']=='data-question')
    assert len(choices)==2 and all(c['action']['kind']=='ask_patch' for c in choices)
    # The choice executes its saved, checked Ask, without another model call.
    click = boot|dict(client_request_id=str(uuid4()), message=None, selection=[], answer_to=None,
        action=choices[0]['action'])
    child, _, child_ports, child_obs = asyncio.run(harness.run_request(db, stream, click))
    assert child[-1]['data']['status'] in ('completed','partial'), child
    assert child_ports.model_calls==0 and child_obs['cells']


@pytest.mark.parametrize('damage', ['held_measure','unheard','wrong_place','incomplete_review','stale_review','numeric_label'])
def test_not_held_tool_rejects_unchecked_semantic_claims(db, ctx, damage):
    stream, boot, ids = setup(db, ctx)
    args = reading(RECORDED['variants'][0], ids)
    if damage=='held_measure': args.update(measure='Rail passengers', heard='rail.passengers')
    if damage=='unheard': args['heard']='invented request'
    if damage=='wrong_place': args['geo']='HU'
    if damage=='incomplete_review': args['reviewed_metric_ids']=[]
    if damage=='stale_review': args['reviewed_metric_ids']=ids[:-1]
    if damage=='numeric_label': args['measure']='Rail network length is 999999'
    text = RECORDED['question']+(' rail.passengers' if damage=='held_measure' else '')
    events, _, _, _ = asyncio.run(harness.run_request(db, stream, harness.text_request(boot,text),
        [dict(name='report_not_held',arguments=args)], route='refusal'))
    assert events[-1]['data']['finish_reason']!='MEASURE_NOT_HELD'
    assert not db.execute('SELECT offer_id FROM conv.web_offer').fetchall()
    assert '999999' not in str(events)


@pytest.mark.parametrize('route', ['statistics','refusal'])
def test_mixed_request_answers_held_part_and_discloses_missing_measure(db, ctx, route):
    from tests.engine.SS.fixtures import ask_value
    from .planner_support import encode_ask
    stream, boot, ids = setup(db, ctx)
    variant=RECORDED['variants'][0]
    value=ask_value(geos=('AT',),first='2010',last='2014')
    value.update(steps=[],outputs=[{'show':'series'}])
    value['measures'][0]['from']={'heard':'rail passenger-kilometres'}
    value['geos'][0]['from']={'heard':'Austria'}
    value['period']['origin']={'heard':'2010 to 2014'}
    args=reading(variant,ids)|{'answerable_ask':encode_ask(value)}
    text=variant['question']+'; also show annual rail passenger-kilometres for Austria from 2010 to 2014'
    calls=[dict(name='report_not_held',arguments=args)]
    if route=='refusal':
        calls.insert(0,dict(name='wrong_skill',arguments={'skill_id':'statistics'}))
    events, live, ports, obs = asyncio.run(harness.run_request(db, stream, harness.text_request(boot,text),
        calls,route=route,second_choice='statistics' if route=='refusal' else None))
    assert events[-1]['data']['finish_reason']=='MEASURE_NOT_HELD', (events,obs['checks'])
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    assert answer['status']=='partial' and answer['claims'] and answer['widget_refs']
    assert all(c['value_refs'] for c in answer['claims'])
    assert all(c['input_refs'] for c in obs['cells'] if c['value'] is not None)
    assert any('Rail network length' in line and 'not held' in line for line in answer['limitations'])
    assert any(a['kind']=='search_web' for a in answer['next_actions'])
    if route=='refusal':
        chain=db.execute('SELECT route_plans FROM conv.agent_run WHERE id=%s',(live['agent_run_id'],)).fetchone()[0]
        assert [entry['skill_id'] for entry in chain]==['refusal','statistics']
        assert len(ports.route_calls)==1 and ports.model_calls==3
        assert ports.skill_run.skill.id=='statistics'
        assert events[-1]['data']['spend_micros']==0


def test_not_held_without_why_does_not_offer_explanations(db, ctx):
    stream, boot, ids = setup(db, ctx)
    variant=dict(question='Rail network length in Austria over time',heard='Rail network length',geo_heard='Austria')
    args=reading(variant,ids)|{'wants_explanation':False}
    events, _, _, _=asyncio.run(harness.run_request(db,stream,harness.text_request(boot,variant['question']),
        [dict(name='report_not_held',arguments=args)],route='refusal'))
    assert events[-1]['data']['finish_reason']=='MEASURE_NOT_HELD',events
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    assert not any('cause' in line for line in answer['limitations'])
    assert all('explanation' not in a['label'] for a in answer['next_actions'])


def test_refusal_mixed_proposal_keeps_coverage_without_wrong_skill_execution(db,ctx):
    from tests.engine.SS.fixtures import ask_value
    from .planner_support import encode_ask
    stream,boot,ids=setup(db,ctx)
    value=ask_value(geos=('AT',),first='2010',last='2014')
    value.update(steps=[],outputs=[{'show':'series'}])
    value['measures'][0]['from']={'heard':'rail passenger-kilometres'}
    value['geos'][0]['from']={'heard':'Austria'}
    value['period']['origin']={'heard':'2010 to 2014'}
    args=reading(RECORDED['variants'][0],ids)|{'answerable_ask':encode_ask(value)}
    text=RECORDED['question']+'; also show annual rail passenger-kilometres for Austria from 2010 to 2014'
    events,_,_,obs=asyncio.run(harness.run_request(db,stream,harness.text_request(boot,text),
        [dict(name='report_not_held',arguments=args)],route='refusal'))
    assert events[-1]['data']['finish_reason']=='MEASURE_NOT_HELD',events
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    assert not answer['claims'] and not obs['cells']
    assert any(c['state']=='covered' for c in answer['coverage'])
    assert any(e['type']=='data-question' and e['data']['options'] for e in events)


def test_no_held_alternatives_still_publishes_durable_not_held_answer(db,ctx):
    stream,boot,ids=setup(db,ctx)
    variant=dict(question='Rail network length in France over time',heard='Rail network length',geo_heard='France')
    args=reading(variant,ids)|{'geo':'FR','wants_explanation':False}
    events,live,_,_=asyncio.run(harness.run_request(db,stream,harness.text_request(boot,variant['question']),
        [dict(name='report_not_held',arguments=args)],route='refusal'))
    assert events[-1]['data']['finish_reason']=='MEASURE_NOT_HELD',events
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    assert not any(c['state']=='covered' for c in answer['coverage'])
    assert [r['event'] for r in stream.read(live['agent_run_id'])['events']]==events


def test_discovery_failure_keeps_coverage_and_held_choices(db,ctx,monkeypatch):
    from railway_engine.tools.web import offers
    def fail(*args,**kwargs):raise ValueError('Scripted optional discovery outage')
    monkeypatch.setattr(offers,'statistics_gap_payload',fail)
    stream,boot,ids=setup(db,ctx)
    events,_,_,_=asyncio.run(harness.run_request(db,stream,harness.text_request(boot,RECORDED['question']),
        [dict(name='report_not_held',arguments=reading(RECORDED['variants'][0],ids))],route='refusal'))
    assert events[-1]['data']['finish_reason']=='MEASURE_NOT_HELD',events
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    assert not answer['next_actions'] and any(c['state']=='covered' for c in answer['coverage'])
    assert any('Web discovery is currently unavailable' in line for line in answer['limitations'])
    assert any(e['type']=='data-question' and e['data']['options'] for e in events)


def test_no_alternatives_cancellation_rolls_back_answer_and_discovery(db,ctx,monkeypatch):
    from railway_engine.runtime.loop import not_held
    original_init=harness.ScriptedPorts.__init__
    original_search=not_held.attach_search
    stopped=[]
    def initialize(self,*args,**kwargs):
        original_init(self,*args,**kwargs)
        stopped.append(self.cancel)
    def cancel_after_offer(*args,**kwargs):
        result=original_search(*args,**kwargs)
        stopped[-1].set()
        return result
    monkeypatch.setattr(harness.ScriptedPorts,'__init__',initialize)
    monkeypatch.setattr(not_held,'attach_search',cancel_after_offer)
    stream,boot,ids=setup(db,ctx)
    variant=dict(question='Rail network length in France over time',heard='Rail network length',geo_heard='France')
    args=reading(variant,ids)|{'geo':'FR','wants_explanation':False}
    events,_,_,_=asyncio.run(harness.run_request(db,stream,harness.text_request(boot,variant['question']),
        [dict(name='report_not_held',arguments=args)],route='refusal'))
    assert events[-1]['data']['status']=='cancelled',events
    assert not db.execute('SELECT offer_id FROM conv.web_offer').fetchall()
    assert not any(e['type']=='data-answer' and 'unheld_measure' in e['data'] for e in events)
