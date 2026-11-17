"""Offer checks must not freeze a second executable evidence scope."""
import asyncio
from copy import deepcopy
from datetime import UTC,datetime,timedelta
from threading import Event
import time
from uuid import uuid4

from railway_engine.runtime.loop.ports import Ports
from railway_engine.api.stream.store import Store
from tests.engine.SS.fixtures import ask_value,question_for,trusted,policy
from tests.engine.RL.test_planner_runtime import run_request,text_request,plan_calls
from railway_engine.ask.wire import encode_ask,encode_patch


def test_preview_two_country_scopes_then_freeze_only_accepted_plan(db,ctx):
    ports=Ports(db,db,db,None,evidence_url='',workspace_url='',cancel=Event(),deadline=time.monotonic()+45)
    async def run():
        first=ask_value(geos=('AT',));second=ask_value(geos=('HU',))
        question=question_for(ask_value())
        a=await ports.preview_statistics(ctx,first,question=question,trusted_context=trusted(first),skill=policy())
        b=await ports.preview_statistics(ctx,second,question=question,trusted_context=trusted(second),skill=policy())
        assert a.pipeline.geos==('AT',) and b.pipeline.geos==('HU',)
        assert not hasattr(a,'manifest_handle') and not hasattr(b,'manifest_handle')
        assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0]==0
        assert db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0]==0
        frozen=await ports.compile_statistics(ctx,first,question=question,trusted_context=trusted(first),skill=policy())
        assert frozen.pipeline.sha256==a.pipeline.sha256
        await ports.preview_statistics(ctx,second,question=question,trusted_context=trusted(second),skill=policy())
        assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0]==1
        result=await ports.execute_statistics(ctx,frozen)
        assert result.answer['status']=='completed'
    asyncio.run(run())


def test_different_country_question_previews_store_choices_without_execution(db,ctx):
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Preview-only question'))
    base=ask_value(geos=('AT',))
    options=[dict(id=g,label='untrusted label 999999',patch=encode_patch({'geos':[{'id':g,'from':{'heard':g}}]})) for g in ('AT','HU')]
    calls=plan_calls(base)[:1]+[dict(name='ask_user',arguments=dict(question='untrusted 888888',base_ask=encode_ask(base),options=options))]
    question=question_for(ask_value())
    events,live,_,_=asyncio.run(run_request(db,stream,text_request(boot,question),calls))
    assert events[-1]['data']['status']=='needs_input',events
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0]==0
    assert db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0]==0
    choices=next(e['data']['options'] for e in events if e['type']=='data-question')
    assert len(choices)==2 and '999999' not in str(events) and '888888' not in str(events)
    chip=boot|dict(client_request_id=str(uuid4()),message=None,selection=[],answer_to=None,action=choices[1]['action'])
    clicked,_,ports,record=asyncio.run(run_request(db,stream,chip))
    assert clicked[-1]['data']['status']=='completed',clicked
    assert ports.model_calls==0 and record['pipeline']['geos']==['HU']
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0]==1
