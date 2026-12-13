"""Report-bound production turns with real compiler, persistence and widgets."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
import time
from uuid import uuid4

import pytest

from railway_engine.api.stream.store import Store
from railway_engine.api.stream.http import terminal
from .planner_support import encode_ask
from railway_engine.ask.wire import encode_patch
from railway_engine.calculations.contracts import validator
from railway_engine.runtime.loop.ports import Ports
from railway_engine.runtime.loop.service import Loop
from railway_engine.widgets.versions.storage import read_complete
from railway_engine.db.serving import ServingStore
from tests.engine.AP.test_statistics_ports import request as planned_ask, QUESTION


class ScriptedPorts(Ports):
    def __init__(self,db,calls,records):
        super().__init__(db,db,db,None,evidence_url='',workspace_url='',cancel=asyncio.Event(),
            deadline=time.monotonic()+45,observation_sink=records.append)
        self.calls=iter(calls)
        self.model_calls=0

    async def complete(self,messages,tools,ctx,step,**kwargs):
        self.model_calls+=1
        if kwargs==dict(phase='final',tool_choice='summary_draft'):
            from .planner_support import summary_reply
            return summary_reply(messages)
        assert kwargs==dict(phase='plan',tool_choice='required')
        call=next(self.calls)
        assert call['name'] in {tool['name'] for tool in tools}
        return dict(tool_call=call|dict(call_id=str(uuid4())),model_attempt_id=str(uuid4()),cost={'settled':0})


def text_request(boot,text=QUESTION,selection=None):
    return boot|dict(client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text=text),
        selection=selection or [],answer_to=None)


def plan_calls(value):
    return [dict(name='catalogue_search',arguments={'lookups':[{'text':'AT','kind':'geo'}]}),
        dict(name='submit_plan',arguments=dict(ask=encode_ask(value),patch=None,base_ref=None))]


def accept_saved_addition(db, stream, boot, before, events, context):
    """A separate test person accepts the one chart after the agent has stopped."""
    from tests.engine.ES.fixtures import accept_proposal
    assert events[-1]['data']['status']=='awaiting_approval',events
    assert not any(e['type'] in ('data-widget','data-answer') for e in events)
    assert stream.snapshot(boot['report_id'])['widgets']==before
    applied=accept_proposal(db,dict(ctx=context,events=events))
    after=stream.snapshot(boot['report_id'])['widgets']
    assert len(after)==len(before)+1
    assert all(widget in after for widget in before)
    return applied['widget']


async def run_request(db,stream,request,calls=(),*,route='statistics',second_choice=None):
    admission=stream.admit(request)
    assert 'error' not in admission,admission
    context=admission['context']
    records=[]
    ports=ScriptedPorts(db,calls,records)
    from .routing_support import routed_ports
    routed_ports(ports,route,second_choice=second_choice)
    events=[]
    # Direct Loop tests bypass the HTTP producer, so retain its real lease
    # heartbeat while checked views compile. Keep the same 15s lease and 45s
    # deadline; a long valid turn must not impersonate a dead producer.
    from railway_engine.runtime.lifecycle import heartbeat_loop
    lifecycle=SimpleNamespace(call=lambda operation,payload: stream.heartbeat(**payload), close=lambda: None)
    beat=asyncio.create_task(heartbeat_loop(lifecycle,context,admission['lease_token'],ports.cancel,
        last_alive=time.monotonic()))
    try:
        async for event in Loop(ports).run(context['workspace_id'],context['conversation_id'],request,
                context=context,cancel=ports.cancel,deadline=ports.deadline):
            validator('schema/stream.schema.json').validate(event)
            events.append(event)
            if event['type']!='data-run':stream.append(context,event)
        stream.finish(context,events[-1])
    finally:
        beat.cancel()
        await asyncio.gather(beat,return_exceptions=True)
    assert len(records)==1 and records[0]['events']==events,events
    validator('schema/agentic-observation.schema.json').validate(records[0])
    return events,context,ports,records[0]


def test_recorded_refusal_second_choice_can_publish_statistics_once(db,ctx):
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Recorded switch proof'))
    calls=[dict(name='wrong_skill',arguments={'skill_id':'statistics'}),plan_calls(planned_ask())[-1]]
    events,live,ports,observation=asyncio.run(run_request(db,stream,text_request(boot),calls,
        route='refusal',second_choice='statistics'))
    assert events[-1]['data']['status']=='completed',events
    assert ports.model_calls==3 and len(ports.route_calls)==1
    assert observation['skill_id']=='refusal' and len(observation['model_calls'])==4
    chain=db.execute('SELECT route_plans FROM conv.agent_run WHERE id=%s',(live['agent_run_id'],)).fetchone()[0]
    assert [(entry['skill_id'],entry['chain_index']) for entry in chain]==[('refusal',0),('statistics',1)]
    assert chain[0]['last_tool_seq']==2 and chain[1]['first_tool_seq']>2
    assert observation['cells'] and all(cell['input_refs'] for cell in observation['cells'] if cell['value'] is not None)


def test_answer_journal_matches_observation_and_has_one_checked_display(db,ctx):
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Answer journal proof'))
    events,live,_,observation=asyncio.run(run_request(db,stream,text_request(boot),plan_calls(planned_ask())))
    journal=stream.read(live['agent_run_id'])['events']
    assert [row['event'] for row in journal]==events==observation['events']
    answers=[row for row in journal if row['event']['type']=='data-answer']
    assert len(answers)==1 and answers[0]['display']['claims']


def test_refusal_offers_checked_choices_without_numeric_execution(db,ctx):
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Refusal choices proof'))
    calls=[dict(name='decline',arguments=dict(reason='unchecked 999999',
        alternatives=[dict(label='unchecked 888888',ask=encode_ask(planned_ask()))]))]
    events,live,ports,observation=asyncio.run(run_request(db,stream,text_request(boot),calls,route='refusal'))
    assert events[-1]['data']['status']=='needs_input',events
    assert not any(event['type']=='data-widget' for event in events)
    assert '999999' not in str(events) and '888888' not in str(events)
    choices=next(event['data']['options'] for event in events if event['type']=='data-question')
    assert len(choices)==1 and observation['skill_id']=='refusal'
    assert not observation['cells']
    chip=boot|dict(client_request_id=str(uuid4()),message=None,selection=[],answer_to=None,action=choices[0]['action'])
    answered,_,chip_ports,_=asyncio.run(run_request(db,stream,chip))
    assert answered[-1]['data']['status']=='completed' and chip_ports.model_calls==0 and not chip_ports.route_calls


def test_real_text_publication_reopen_and_model_free_older_chip(db,ctx):
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Statistics runtime proof'))
    value=planned_ask()
    value['highlight']=[{'id':'AT','from':{'heard':'AT'}}]
    events,live,ports,observation=asyncio.run(run_request(db,stream,text_request(boot),plan_calls(value)))
    assert events[-1]['data']['status']=='completed',events
    assert ports.model_calls==3
    assert len(ports.route_calls)==1 and len(observation['model_calls'])==4
    assert observation['cells'] and observation['pipeline']
    widgets=[event['data'] for event in events if event['type']=='data-widget']
    assert widgets
    reopened=asyncio.run(ports.widget(live,widgets[-1]['widget_id'],None))
    source=read_complete(ServingStore(db),live,reopened['spec']['sources'][0]['handle'])
    assert source['kind']=='analysis'
    assert source['render_tables']['pipeline_highlight']==['AT']
    assert source['render_tables']['pipeline_operation']=='change.pct'
    assert source['render_tables']['native_handles']
    assert all(row['values']['_vw_highlight']=='selected' for row in reopened['presentation']['render_tables']['main'])
    choice=next(event['data']['items'][0]['action'] for event in events
        if event['type']=='data-suggestions' and event['data']['items'])
    # A newer answer does not invalidate the older answer's own saved action.
    before=stream.snapshot(boot['report_id'])['widgets']
    newer,newer_ctx,_,_=asyncio.run(run_request(db,stream,text_request(boot),plan_calls(value)))
    accept_saved_addition(db,stream,boot,before,newer,newer_ctx)
    chip=boot|dict(client_request_id=str(uuid4()),message=None,selection=[],answer_to=None,action=choice)
    before=stream.snapshot(boot['report_id'])['widgets']
    follow,follow_ctx,chip_ports,_=asyncio.run(run_request(db,stream,chip))
    accept_saved_addition(db,stream,boot,before,follow,follow_ctx)
    assert chip_ports.model_calls==0


def test_checked_question_is_durable_and_click_never_calls_model(db,ctx):
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Question proof'))
    value=planned_ask()
    calls=plan_calls(value)[:1]+[dict(name='ask_user',arguments=dict(question='unchecked 999999',base_ask=encode_ask(value),
        options=[dict(id='full',label='unchecked 888888',patch=encode_patch({'period':{'from':'2010'}})),
                 dict(id='series',label='unchecked 777777',patch=encode_patch({'outputs':[{'show':'series'}]}))]))]
    events,live,ports,_=asyncio.run(run_request(db,stream,text_request(boot),calls))
    assert events[-1]['data']['status']=='needs_input',repr(events)
    question=next(e['data'] for e in events if e['type']=='data-question')
    assert len(question['options'])==2 and '999999' not in str(events)
    assert not any(e['type']=='data-widget' for e in events)
    chip=boot|dict(client_request_id=str(uuid4()),message=None,selection=[],answer_to=None,action=question['options'][1]['action'])
    answered,_,chip_ports,_=asyncio.run(run_request(db,stream,chip))
    assert answered[-1]['data']['status']=='completed',answered
    assert chip_ports.model_calls==0


def test_selected_followup_reuses_authorized_ask_and_stale_widget_stops(db,ctx):
    from railway_engine.runtime.loop.chips import selected_reading
    from railway_engine.runtime.loop.turn_state import TurnState,BudgetedPorts
    from railway_engine.runtime.loop.ports import TurnFailure
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Follow-up proof'))
    events,live,ports,_=asyncio.run(run_request(db,stream,text_request(boot),plan_calls(planned_ask())))
    assert events[-1]['data']['status']=='completed',events
    data=next(e['data'] for e in events if e['type']=='data-widget')
    full=asyncio.run(ports.widget(live,data['widget_id'],None))
    pin=dict(kind='widget',widget_id=data['widget_id'],version=full['spec']['version'],
        render_hash=full['presentation']['render_hash'],row_ids=[],keys={},range=None,column=None,passage_id=None,char_span=None)
    ref=next(e['data']['stored_ask_ref'] for e in events if e['type']=='data-understood')
    from .intent_fixtures import requirement
    calls=plan_calls(planned_ask())[:1]+[dict(name='submit_plan',arguments=dict(ask=None,
        patch=encode_patch({'outputs':[{'show':'series'}], 'requested':[requirement('series')]}),base_ref=ref))]
    before=stream.snapshot(boot['report_id'])['widgets']
    follow,follow_ctx,_,record=asyncio.run(run_request(db,stream,text_request(boot,'keep the original series',[pin]),calls))
    accept_saved_addition(db,stream,boot,before,follow,follow_ctx)
    assert record['ask']['measures']==planned_ask()['measures']
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    stale=text_request(boot,selection=[pin|dict(render_hash='0'*64)])
    with pytest.raises(TurnFailure) as error:
        asyncio.run(selected_reading(BudgetedPorts(ports,turn),stale,live,turn=turn))
    assert error.value.code=='STALE_VERSION'


def test_correction_undo_retains_checked_recovery_question(db,ctx,monkeypatch):
    from railway_engine.runtime.loop import statistics_turn
    original=statistics_turn.publish_reading
    failures=[]
    async def publish(*args,**kwargs):
        try:return await original(*args,**kwargs)
        except Exception as exc:
            import traceback
            failures.append(traceback.format_exc())
            raise
    monkeypatch.setattr(statistics_turn,'publish_reading',publish)
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Correction proof'))
    value=planned_ask()
    value['geos']=[{'id':'AT','from':{'heard':'austira'}}]
    question=QUESTION.replace('AT','austira')
    events,_,_,_=asyncio.run(run_request(db,stream,text_request(boot,question),plan_calls(value)))
    assert events[-1]['data']['status']=='completed',(failures,repr(events))
    correction=next(e['data']['items'][0] for e in events if e['type']=='data-corrections' and e['data']['items'])
    chip=boot|dict(client_request_id=str(uuid4()),message=None,selection=[],answer_to=None,action=correction['undo'])
    undone,_,ports,_=asyncio.run(run_request(db,stream,chip))
    assert undone[-1]['data']['status']=='needs_input',undone
    assert 2<=len(next(e['data']['options'] for e in undone if e['type']=='data-question'))<=4
    assert ports.model_calls==0 and not any(e['type']=='data-widget' for e in undone)


def test_new_native_and_derived_widgets_keep_sources_why_identity_and_control_undo(db,ctx):
    from railway_engine.skills.explain_change.legacy import saved_subjects
    from railway_engine.api.stream.widget_actions import WidgetActions
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='New widget compatibility'))
    events,live,ports,_=asyncio.run(run_request(db,stream,text_request(boot),plan_calls(planned_ask())))
    assert events[-1]['data']['status']=='completed',events
    widgets=[e['data'] for e in events if e['type']=='data-widget']
    assert len(widgets)==3  # Native line and derived bar/table.
    for widget in widgets:
        full=asyncio.run(ports.widget(live,widget['widget_id'],None))
        original=deepcopy(full['spec'])
        pin=dict(kind='widget',widget_id=widget['widget_id'],version=full['spec']['version'],
            render_hash=full['presentation']['render_hash'],row_ids=[],keys={},range=None,column=None,passage_id=None,char_span=None)
        subjects=asyncio.run(saved_subjects(ports,text_request(boot,'Why did this change?',[pin]),live))
        assert len(subjects)==1
        subject=subjects[0]
        assert (subject.metric_id,subject.geo,subject.period_from,subject.period_to)==('rail.passenger_km','AT','2010','2014')
        native=read_complete(ServingStore(db),live,subject.series_ref['handle'])
        assert native['kind']=='stats_query'
        for evidence in widget['render_tables']['main'][0]['evidence_ids']:
            captured=stream.inspect(live['agent_run_id'],evidence)['captures']
            assert captured and all(c['record_id'] for c in captured)
        actions=WidgetActions(db)
        request={key:boot[key] for key in ('conversation_id','report_id')}
        edit=request|dict(client_request_id=str(uuid4()),base_version=full['spec']['version'],
            render_hash=full['presentation']['render_hash'],kind='view',preset='table',base_period=None)
        changed=actions.mutate(stream.scope,widget['widget_id'],edit)
        assert changed['ok'],changed
        now=asyncio.run(ports.widget(live,widget['widget_id'],None))
        undo=request|dict(client_request_id=str(uuid4()),base_version=now['spec']['version'],
            render_hash=now['presentation']['render_hash'],scope='call')
        reverted=actions.mutate(stream.scope,widget['widget_id'],undo,undo=True)
        assert reverted['ok'],reverted
        restored=asyncio.run(ports.widget(live,widget['widget_id'],None))
        assert restored['spec']['sources']==original['sources']
        assert restored['spec']['view']==original['view']
