from copy import deepcopy
import json

from railway_engine.runtime.routing.service import router_messages


def test_resolved_conversation_subjects_reach_the_router_without_source_text():
    history=[dict(run_id='opening', subjects=dict(measures=['rail.passenger_km'],geos=['CZ','AT'],
        period={'from':'2016','to':'2016'},frequency='A'), widgets=[dict(widget_id='w',version=1)])]
    messages=router_messages('And the second country in 2017?',task=None,selection=[],references=history)
    payload=json.loads(messages[-1]['content'])
    assert payload['references']==history
    assert payload['references'][0]['subjects']['geos']==['CZ','AT']


def test_reference_projection_keeps_order_and_proof_but_omits_untrusted_prose():
    from railway_engine.runtime.loop.references import reference_subjects
    ask=dict(measures=[{'metric':'rail.passenger_km','from':{'heard':'poison'}}],
        geos=[{'id':'CZ'},{'id':'AT'}],period={'from':'2016','to':'2018','origin':{'heard':'poison'}},
        frequency={'value':'A'},publisher=None,not_applied=[{'text':'poison'}])
    before=deepcopy(ask)
    subjects,proof=reference_subjects(ask,'conversation.opening')
    assert subjects['geos']==['CZ','AT']
    assert subjects['period']=={'from':'2016','to':'2018'}
    assert set(proof['conversation.opening']) >= {'CZ','AT','rail.passenger_km','A','2016/2018','2016','2018'}
    assert 'poison' not in json.dumps([subjects,proof])
    assert ask==before


def test_recorded_opening_has_explicit_country_positions_and_series_scope():
    from pathlib import Path
    from railway_engine.runtime.loop.references import reference_subjects
    ask=json.loads((Path(__file__).parents[2]/'fixtures/RL/recorded-cz-opening-subjects.json').read_text())
    subjects,proof=reference_subjects(ask,'conversation.1')
    assert subjects['country_positions']==[dict(position=1,geo='CZ'),dict(position=2,geo='AT')]
    assert subjects['series']==[dict(position=i,metric='rail.passenger_km',geo=geo,
        period={'from':'2016','to':'2016'},frequency='A',publisher=ask['publisher']['id'])
        for i,geo in enumerate(('CZ','AT'),1)]
    assert proof['conversation.1'].count('AT')==1


def test_ordered_reference_binding_reaches_planning_without_a_chart(monkeypatch):
    from railway_engine.runtime.loop.references import reference_subjects
    from .test_agentic_planning import fixture,submit
    subjects,_=reference_subjects(dict(measures=[{'metric':'rail.passenger_km'}],
        geos=[{'id':'CZ'},{'id':'AT'}],period={'from':'2016','to':'2016'},frequency={'value':'A'}),'conversation.1')
    run,ports,_,_=fixture(monkeypatch,[submit()],question='And the second country in 2017?')
    ports.conversation_references=[dict(origin_key='conversation.1',subjects=subjects,widgets=[])]
    asyncio=__import__('asyncio');asyncio.run(run())
    messages=ports.calls[0][0]
    context=json.loads(messages[1]['content'])
    assert context['references'][0]['subjects']['country_positions'][1]==dict(position=2,geo='AT')
    guidance=' '.join(m['content'] for m in messages if m['role']=='system')
    assert 'country_positions' in guidance and 'explicit values in the current question override' in guidance
    assert messages[-1]==dict(role='user',content='And the second country in 2017?')


def test_followup_uses_the_durable_ordered_subject_without_selection(db,ctx):
    import asyncio
    from uuid import uuid4
    from railway_engine.api.stream.store import Store
    from railway_engine.ask.wire import encode_ask
    from .test_planner_runtime import planned_ask,run_request,text_request,accept_saved_addition
    from .intent_fixtures import requirement
    # Use the real compiler and persistence; only semantic model output is scripted.
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Ordered subjects'))
    opening=planned_ask()
    opening.update(geos=[{'id':'HU','from':{'heard':'HU'}},{'id':'AT','from':{'heard':'AT'}}],
                   steps=[],outputs=[{'show':'series'}],requested=[requirement('series',unit='MIO_PKM',
                       geos=['HU','AT'],start='2010',end='2014')])
    def calls(value):return [dict(name='submit_plan',arguments=dict(ask=encode_ask(value),patch=None,base_ref=None))]
    events,_,_,_=asyncio.run(run_request(db,stream,text_request(boot,'rail passenger kilometres HU AT 2010-2014'),calls(opening)))
    assert events[-1]['data']['finish_reason']=='answered',events
    followup=deepcopy(opening)
    followup.update(measures=[{'metric':'rail.passenger_km','from':{'context':'conversation.1'}}],
        geos=[{'id':'AT','from':{'context':'conversation.1'}}],
        period={'from':'2011','to':'2011','origin':{'heard':'2011'}},
        requested=[requirement('series',unit='MIO_PKM',geos=['AT'],start='2011',end='2011')])
    before=stream.snapshot(boot['report_id'])['widgets']
    events,live,ports,obs=asyncio.run(run_request(db,stream,text_request(boot,'And the second country in 2011?'),calls(followup)))
    assert ports.conversation_references[0]['subjects']['geos']==['HU','AT']
    assert obs['pipeline']['geos']==['AT'],obs
    assert events[-1]['data']['status'] in ('completed','partial','awaiting_approval'),events
    accept_saved_addition(db,stream,boot,before,events,live)
    third=deepcopy(followup)
    third.update(measures=[{'metric':'rail.passenger_km','from':{'context':'conversation.2'}}],
        geos=[{'id':'HU','from':{'heard':'HU'}}],period={'from':'2011','to':'2011','origin':{'context':'conversation.2'}},
        requested=[requirement('series',unit='MIO_PKM',geos=['HU'],start='2011',end='2011')])
    events,_,ports,obs=asyncio.run(run_request(db,stream,text_request(boot,'And HU for those same years?'),calls(third)))
    assert ports.conversation_references[-1]['subjects']['period']=={'from':'2011','to':'2011'}
    assert obs['pipeline']['geos']==['HU'] and obs['pipeline']['period_from']=='2011'
