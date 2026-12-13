"""Selected-edit routing and display boundary with deterministic inputs."""
from tests.engine.PA.helpers import approved_call
import importlib.util
import pytest
from tests.engine.W.helpers import annotation,create
from railway_engine.widgets.versions import WidgetVersions


def test_edit_router_has_been_removed():
    assert importlib.util.find_spec('railway_engine.runtime.routing.widget_edit') is None



def test_model_status_text_is_derived_and_note_refused(h):
    service=WidgetVersions(h.conn); first=create(service,h,handle=h.right); wid=first['spec']['id']
    result=approved_call(service, 'widget_annotate',annotation(wid,kind='status_callout',status='estimated',text='FAKE claim 999'),h.ctx(1))
    assert result['ok'],result
    note=result['spec']['annotations'][-1]
    assert note['text']=='Estimated values are marked.'
    count=h.counts()
    bad=approved_call(service, 'widget_annotate',annotation(wid,text='Unbound claim'),h.ctx(2))
    assert bad['code']=='UNSUPPORTED_FEATURE'
    assert h.counts()==count


@pytest.mark.parametrize('scenario',['success','provider_failure','foreign_target','cancel_after_commit','slow_generation'])
def test_selected_turn_proposes_one_index_until_human_accepts(live_database_url,scenario,tmp_path,monkeypatch):
    database_url=live_database_url
    import asyncio,time
    from types import SimpleNamespace
    from railway_engine.runtime.loop import edit
    elapsed=[0]
    monotonic=time.monotonic
    if scenario=='slow_generation':
        monkeypatch.setattr(edit,'time',SimpleNamespace(monotonic=lambda:monotonic()+elapsed[0]))
    from uuid import uuid4
    import psycopg
    from railway_engine.runtime.loop.ports import Ports
    from railway_engine.runtime.loop.service import Loop
    from railway_engine.tools.workspace.service import WorkspaceTools
    from tests.engine.W.helpers import Harness,rescale
    class Script:
        calls=0
        def complete(self,*args,**kwargs):
            self.calls+=1
            if scenario=='slow_generation' and self.calls==1: elapsed[0]=11
            if scenario=='provider_failure' and self.calls==2: raise RuntimeError('Synthetic provider failure')
            target=str(uuid4()) if scenario=='foreign_target' else wid
            return dict(cost={'settled':0},tool_call=dict(call_id=str(self.calls),name='step_rescale' if self.calls==1 else 'final_answer',arguments=rescale(target) if self.calls==1 else dict(status='completed',reason=None,answer_type='widget_change',claims=[],verdicts=[],coverage=[],widget_refs=[],limitations=[],question=None,next_actions=[])))
    async def exercise(db,h):
        model=Script();signal=asyncio.Event();ports=Ports(db,db,db,model,evidence_url='',workspace_url='',cancel=signal,deadline=time.monotonic()+15)
        from tests.engine.RL.planner_support import SelectedModel
        ports.gateway=SelectedModel(model,db,h.context)
        async def direct(name,args,c):
            result=WorkspaceTools(WidgetVersions(db),expires_at=ports.expires_at,manifest_handle=ports.manifest_handle).call(name,args,c)
            if scenario=='cancel_after_commit':signal.set()
            return result,{}
        ports.tool=direct
        request=dict(conversation_id=h.context['conversation_id'],report_id=None,client_request_id=uuid4().hex,message=dict(id=str(uuid4()),text='Index to 2010'),selection=[dict(kind='widget',widget_id=wid,version=1,render_hash=full['presentation']['render_hash'],row_ids=[],keys={},column=None,range=None,passage_id=None,char_span=None)],answer_to=None)
        context=h.context|dict(origin='chat',task_id=h.turn,turn_id=h.turn,agent_run_id=h.run)
        events=[e async for e in Loop(ports).run(context['workspace_id'],context['conversation_id'],request,context=context,cancel=signal,deadline=ports.deadline)]
        return events,model.calls
    with psycopg.connect(database_url,autocommit=True) as db:
        from types import SimpleNamespace
        from railway_engine.api.stream.store import Store
        from tests.engine.BE.live_fixture import publish_catalogue,saved_widget,request
        publish_catalogue(db,tmp_path)
        seed,selected=saved_widget(db)
        stream=Store(database_url,database_url,seed['workspace_id'],seed['user_id'])
        live=stream.admit(request(seed,'Index to 2010',selection=[selected]))['context']
        h=SimpleNamespace(context=live,turn=live['task_id'],run=live['agent_run_id'])
        service=WidgetVersions(db);wid=selected['widget_id'];full=WorkspaceTools(service).read(live,wid)
        events,calls=asyncio.run(exercise(db,h))
        if scenario=='foreign_target':
            assert events[-1]['data']['finish_reason']=='SCOPE_MISMATCH',events
            assert service.read(h.context,wid)['spec']['version']==1
            assert calls==1
            return
        assert events[-1]['data']['status']=='awaiting_approval',events
        assert calls==1  # No second model call can claim or bypass acceptance.
        assert not [e for e in events if e['type']=='data-widget']
        assert service.read(h.context,wid)['spec']['version']==1
        stream.finish(live,events[-1])
        from tests.engine.ES.fixtures import accept_proposal
        accept_proposal(db,dict(ctx=live,events=events))
        saved=service.read(h.context,wid)
        assert saved['spec']['version']==2
        assert saved['execution']['table'][0]['cells'][saved['spec']['view']['slots']['y']]['value']=='100'



def test_unsupported_edit_is_local_refusal():
    from uuid import uuid4
    from railway_engine.runtime.routing.edit_request import resolve_edit_request
    from railway_engine.runtime.loop.edit_scope import initial_outcomes
    selected=dict(kind='widget',widget_id=str(uuid4()),version=1,render_hash='a'*64)
    from tests.engine.ES.plans import plan_for
    slots=resolve_edit_request(plan_for('show it per capita'),selection=[selected])
    assert len(slots.operations)==1 and slots.operations[0].kind=='unsupported'
    result=initial_outcomes(slots)
    assert result[slots.operations[0].id]['state']=='refused'
    assert result[slots.operations[0].id]['code']=='UNSUPPORTED_FEATURE'


def test_status_callout_cannot_label_an_observed_row_as_estimated(h):
    service=WidgetVersions(h.conn);first=create(service,h);wid=first['spec']['id']
    appended=approved_call(service, 'step_append',dict(widget_id=wid,position='auto',show=True,handle=h.right),h.ctx(1))
    row=next(r for r in appended['execution']['table'] if r['values']['geo']=='A')
    before=h.counts()
    result=approved_call(service, 'widget_annotate',annotation(wid,kind='status_callout',status='estimated',row_id=row['row_id']),h.ctx(2))
    assert result['code']=='UNKNOWN_STATUS_GROUP',result
    assert h.counts()==before


@pytest.mark.parametrize('text',['Undo','Undo turn'])
def test_chat_undo_requires_acceptance_before_restoring_saved_values(database_url,text):
    import asyncio,time
    from uuid import uuid4
    import psycopg
    from railway_engine.runtime.loop.ports import Ports
    from railway_engine.runtime.loop.service import Loop
    from railway_engine.tools.workspace.service import WorkspaceTools
    from tests.engine.W.helpers import Harness,rescale
    class NoModel:
        def complete(self,*args,**kwargs):
            raise AssertionError('Undo must not invoke a model')
    async def exercise(db,h,full):
        signal=asyncio.Event();ports=Ports(db,db,db,NoModel(),evidence_url='',workspace_url='',cancel=signal,deadline=time.monotonic()+15)
        from tests.engine.RL.routing_support import routed_ports
        routed_ports(ports,'widget-undo')
        request=dict(conversation_id=h.context['conversation_id'],report_id=None,client_request_id=uuid4().hex,message=dict(id=str(uuid4()),text=text),selection=[dict(kind='widget',widget_id=full['spec']['id'],version=2,render_hash=full['presentation']['render_hash'],row_ids=[],keys={},column=None,range=None,passage_id=None,char_span=None)],answer_to=None)
        context=h.context|dict(origin='chat',task_id=h.turn,turn_id=h.turn,agent_run_id=h.run)
        events=[e async for e in Loop(ports).run(context['workspace_id'],context['conversation_id'],request,context=context,cancel=signal,deadline=ports.deadline)]
        assert len(ports.route_calls)==1
        return events
    with psycopg.connect(database_url,autocommit=True) as db:
        h=Harness(db);h.left=h.source([('A','2010','20'),('A','2011','25'),('A','2012','30')])
        v=WidgetVersions(db);first=create(v,h);wid=first['spec']['id']
        assert approved_call(v, 'step_rescale',rescale(wid),h.ctx(1))['ok']
        h.store.finish_run(h.context|dict(agent_run_id=h.run,task_id=h.turn),h.run,dict(status='completed',terminal_reason='fixture'))
        h.turn=str(uuid4());h.run=h.new_run(h.turn);h.seq=0
        events=asyncio.run(exercise(db,h,WorkspaceTools(v).read(h.context,wid)))
        assert events[-1]['data']['status']=='awaiting_approval'
        assert v.read(h.context,wid)['spec']['version']==2
        from tests.engine.ES.fixtures import accept_proposal
        accept_proposal(db,dict(ctx=h.context|{'agent_run_id':h.run},events=events))
        assert events[-1]['data']['spend_micros']==0
        saved=v.read(h.context,wid)
        assert saved['spec']['version']==3
        assert saved['version']['data_hash']==first['version']['data_hash']
