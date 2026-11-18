"""QA050: do not hide the one checked alternative behind NO_EVIDENCE."""
import asyncio
from uuid import uuid4

from railway_engine.api.stream.store import Store
from railway_engine.ask.wire import encode_ask, encode_patch
from tests.engine.SS.fixtures import ask_value, question_for
from tests.engine.RL.test_planner_runtime import run_request, text_request, plan_calls


def test_one_valid_clarification_option_replays_and_answers_in_same_conversation(db, ctx):
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Checked alternative'))
    base=ask_value(geos=('AT',),first='2014',last='2014')
    options=[dict(id='native',label='Use published passenger-km',patch=encode_patch({'normalization':None})),
        dict(id='per-person',label='Per person',patch=encode_patch({'normalization':dict(kind='per_capita',
            origin={'heard':'per person'},denominator={'metric':'population','from':{'heard':'population'}})}))]
    calls=plan_calls(base)[:1]+[dict(name='ask_user',arguments=dict(
        question='Which comparison would you like?',base_ask=encode_ask(base),options=options))]
    request=text_request(boot,question_for(base)+' per person population')
    events,live,_,_=asyncio.run(run_request(db,stream,request,calls))
    assert events[-1]['data']['status']=='needs_input', events
    question=next(e['data'] for e in events if e['type']=='data-question')
    assert len(question['options'])==1
    assert 'Rail passenger' in question['options'][0]['label']
    assert question['allow_free_text']
    assert any('denominator' in note for note in question['explanations'])
    journal=stream.read(live['agent_run_id'])['events']
    assert question==next(e['event']['data'] for e in journal if e['event']['type']=='data-question')
    chip=boot|dict(client_request_id=str(uuid4()),message=None,selection=[],answer_to=None,action=question['options'][0]['action'])
    answered,context,ports,_=asyncio.run(run_request(db,stream,chip))
    assert context['conversation_id']==live['conversation_id']
    assert ports.model_calls==0 and answered[-1]['data']['status']=='completed'


def test_question_describes_the_checked_choice_instead_of_generic_reading(db,ctx):
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Clarify countries'))
    base=ask_value(geos=('AT',))
    calls=plan_calls(base)[:1]+[dict(name='ask_user',arguments=dict(question='Which country would you like?',
        base_ask=encode_ask(base),options=[dict(id=g,label=g,patch=encode_patch({'geos':[{'id':g,'from':{'heard':g}}]})) for g in ('AT','HU')]))]
    events,_,_,_=asyncio.run(run_request(db,stream,text_request(boot,question_for(ask_value())),calls))
    question=next(e['data'] for e in events if e['type']=='data-question')
    assert 'country' in question['text']
    assert len(question['options'])==2
