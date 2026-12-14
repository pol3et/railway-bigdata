"""U06-U10/U14: real runtime/tools with scripted model replies only."""
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
import time
from uuid import uuid4
import psycopg
import pytest

from railway_engine.review import canonical
from railway_engine.runtime.loop import service, project
from railway_engine.runtime.routing import project_checks
from railway_engine.runtime.loop import publication
from railway_engine.runtime.loop.policy import EvaluationPolicy, ISOLATION
from railway_engine.widgets.versions import WidgetVersions
from railway_engine.tools.workspace.service import WorkspaceTools
from tests.engine.RL.support import LocalPorts, Scripted
from tests.engine.RL.conftest import db, ctx
from tests.engine.AR.system import ProjectModel
from tests.engine.BE.live_fixture import request, saved_widget


class ScopePorts(LocalPorts):
    async def tool(self,name,args,ctx):
        if name in ('step_rescale','step_append','widget_annotate'):
            return WorkspaceTools(WidgetVersions(self.workspace),expires_at=self.expires_at,
                manifest_handle=self.manifest_handle).call(name,args,ctx),{}
        return await super().tool(name,args,ctx)


async def drive(db, context, model, arm, monkeypatch, *, text=None, selection=None, cancel=None, deadline=None):
    cancel = cancel or asyncio.Event()
    deadline = deadline or time.monotonic()+45
    message=request(context,text or 'Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014',selection=selection)
    from tests.engine.RL.planner_support import RoutedModel
    # Explicit fixture identity; no question classifier is part of the test arm.
    ident='project-finding' if isinstance(model,ProjectModel) else 'widget-edit' if selection else 'statistics'
    model=RoutedModel(model,ident)
    if not message['selection']:
        from railway_engine.api.stream.store import Store
        stream=Store(db.info.dsn,db.info.dsn,context['workspace_id'],context['user_id'])
        boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Checkpoint routed treatment'))
        message.update(boot)
        context=stream.admit(message)['context']
    captures=[]; route_captures=[]; opened=[]
    original_complete=model.complete
    def complete(role,messages,*args,**kwargs):
        (route_captures if kwargs.get('tool_choice')=='route_decision' else captures).append(deepcopy(messages))
        return original_complete(role,messages,*args,**kwargs)
    model.complete=complete
    @asynccontextmanager
    async def ports(ctx,cancel,deadline,**kwargs):
        with psycopg.connect(db.info.dsn,autocommit=True) as api, psycopg.connect(db.info.dsn,autocommit=True) as evidence, psycopg.connect(db.info.dsn,autocommit=True) as workspace:
            selected=ScopePorts(api,evidence,workspace,model,evidence_url='',workspace_url='',cancel=cancel,deadline=deadline)
            opened.append(selected)
            yield selected
    monkeypatch.setattr(service,'open_ports',ports)
    policy=EvaluationPolicy(arm,arm=='engine',arm=='engine','a'*64)
    events=[e async for e in service.run_turn(context['workspace_id'],context['conversation_id'],message,
        context=context,cancel=cancel,deadline=deadline,evaluation_policy=policy)]
    return dict(events=events,captures=captures,route_captures=route_captures,ports=opened[0],context=context)


def final(result):
    return next((e['data'] for e in result['events'] if e['type']=='data-answer'),None)


def test_u09_bounded_description_names_actual_treatment():
    from railway_engine.evaluation.arms.bounded import service as bounded
    assert 'statistics' in bounded.__doc__.lower()
    assert 'retained' in bounded.__doc__.lower()


@pytest.mark.parametrize('arm',['engine','bounded'])
@pytest.mark.parametrize('damage',[None,'number','subject'])
def test_u06_statistics_switch_at_real_entrypoint(db,ctx,monkeypatch,arm,damage):
    calls=[]; actual=publication.answer_projection
    def checked(*args,**kwargs):
        calls.append(deepcopy(args[0]));return actual(*args,**kwargs)
    monkeypatch.setattr(publication,'answer_projection',checked)
    class Model(Scripted):
        def complete(self,*args,**kwargs):
            result=super().complete(*args,**kwargs)
            if damage and result['tool_call']['name']=='submit_plan':
                result['tool_call']=dict(name='final_answer',call_id=result['tool_call']['call_id'],arguments=dict(
                    claims=[dict(text='The value is 999999.' if damage=='number' else 'Germany changed by {v1}.')]))
            return result
    result=asyncio.run(drive(db,ctx,Model(),arm,monkeypatch))
    assert bool(calls)==(damage is None)  # Both arms share host projection; malformed calls never reach it.
    terminal=result['events'][-1]['data']
    if damage:
        assert terminal['status']!='completed'
        assert not final(result)['claims']
    else:
        assert terminal['status']=='completed',terminal
        assert final(result)['claims']
    assert (result['captures'][0][0]['content']==ISOLATION)==(arm=='engine')
    from railway_engine.evaluation.checkpoint.comparison_scope import _canonical_scope
    observed=(['isolation_prefix'] if result['captures'][0][0]['content']==ISOLATION else [])
    if calls:observed.append('statistics_host_projection')
    if damage is None:
        assert sorted(observed)==sorted(_canonical_scope()['route_checks']['statistics'][arm])


@pytest.mark.parametrize('arm',['engine','bounded'])
@pytest.mark.parametrize('damage',[None,'irrelevant','money','foreign_quote','wrong_evidence','unicode_span'])
def test_u07_u08_project_keeps_validator_and_quote_authority(db,monkeypatch,tmp_path,arm,damage):
    from tests.engine.AR import fixtures
    from railway_engine.review.project.service import prepare
    from db.tests.TC.test_manifests import context as run_context
    if damage=='irrelevant':
        publish=fixtures.publish_document
        def irrelevant(db,root,**kwargs):
            kwargs['text']='🚆 Synthetic railway platforms have passenger shelters.'
            return publish(db,root,**kwargs)
        monkeypatch.setattr(fixtures,'publish_document',irrelevant)
    f=fixtures.project_fixture(db,tmp_path/'project')
    proposal=prepare(f['review'],f['spec'])
    fixtures.accept_bundle(f,proposal['bundle'])
    context=run_context(db)
    context.update(turn_id=context['task_id'],tool_call_id=None,base_version=None,task=None)
    for key in ('source_asof','system_asof'):context[key]=context[key].replace('+00:00','Z')
    checks=[]; actual=project_checks.validate_project_answer
    def checked(*args,**kwargs):
        checks.append(deepcopy(args[0]));return actual(*args,**kwargs)
    monkeypatch.setattr(project_checks,'validate_project_answer',checked)
    class Model(ProjectModel):
        def complete(self,*args,**kwargs):
            result=super().complete(*args,**kwargs)
            if result['tool_call']['name']=='final_answer':
                draft=result['tool_call']['arguments']
                quote=next(c for c in draft['claims'] if c['quote_refs'])
                if damage=='money':next(c for c in draft['claims'] if c['value_refs'])['text']='Total budget is 999999 EUR.'
                if damage=='foreign_quote':quote['quote_refs'][0]['passage_id']=str(uuid4())
                if damage=='wrong_evidence':quote['evidence_ids']=[str(uuid4())]
                if damage=='unicode_span':quote['quote_refs'][0]['end']+=1
            return result
    result=asyncio.run(drive(db,context,Model(f['project']),arm,monkeypatch,
        text="What do accepted sources report about "+f['name']+"'s cost?"))
    terminal=result['events'][-1]['data']
    if damage:
        assert terminal['status']!='completed',terminal
        assert not final(result)['claims']
    else:
        assert terminal['status']=='completed',terminal
        answer=final(result)
        assert f['doc']['text'] in canonical(answer)
        assert answer['verdicts'][0]['label']=='insufficient_evidence'
        assert 'unchecked' in answer['verdicts'][0]['note']
    if damage not in ('foreign_quote','unicode_span'):assert checks
    from pathlib import Path
    prompt=(Path(__file__).resolve().parents[3]/'config/skills/project-finding/instructions.md').read_text()
    assert any(m['content']==prompt for m in result['captures'][0])
    assert 'untrusted' in prompt.lower()
    assert (result['captures'][0][0]['content']==ISOLATION)==(arm=='engine')
    if damage is None:
        from railway_engine.evaluation.checkpoint.comparison_scope import _canonical_scope
        observed=['project_prompt_isolation']
        if result['captures'][0][0]['content']==ISOLATION:observed.append('isolation_prefix')
        if checks:observed.append('project_finalizer')
        assert sorted(observed)==sorted(_canonical_scope()['route_checks']['project_audit'][arm])


@pytest.mark.parametrize('damage',['foreign_quote','wrong_evidence','unicode_span','unread'])
def test_u08_lexical_never_imports_unread_or_forged_spans(damage):
    from tests.engine.BL.conftest import window,answer
    from railway_engine.evaluation.arms.lexical.prompt import resolve_answer,messages
    p=window();draft=answer(p);claim=draft['claims'][0]
    assert 'untrusted data' in messages('Question',[p])[0]['content']
    windows=[p]
    if damage=='foreign_quote':claim['quote_refs'][0]['passage_id']=str(uuid4())
    if damage=='wrong_evidence':claim['evidence_ids']=[str(uuid4())]
    if damage=='unicode_span':claim['quote_refs'][0]['end']=len(p['text'])+1
    if damage=='unread':windows=[]
    with pytest.raises(ValueError):resolve_answer(draft,windows)


@pytest.mark.parametrize('arm',['engine','bounded'])
@pytest.mark.parametrize('damage',['unrequested','changed_target','stale'])
def test_u10_mutation_admission_is_shared(db,monkeypatch,arm,damage):
    from railway_engine.api.stream.store import Store
    from tests.engine.ES.fixtures import Script
    from tests.engine.W.helpers import rescale,annotation
    seed,selection=saved_widget(db);wid=selection['widget_id']
    text='Index to 2010'
    stream=Store(db.info.dsn,db.info.dsn,seed['workspace_id'],seed['user_id'])
    admitted=stream.admit(request(seed,text,selection=[selection]))
    context=admitted['context']
    if damage=='stale':selection=selection|dict(version=99)
    call=('widget_annotate',annotation(wid,text=None)) if damage=='unrequested' else ('step_rescale',rescale(str(uuid4()) if damage=='changed_target' else wid))
    result=asyncio.run(drive(db,context,Script([call]),arm,monkeypatch,text=text,selection=[selection]))
    assert result['events'][-1]['data']['status']!='completed'
    assert WorkspaceTools(WidgetVersions(db)).read(seed,wid)['spec']['version']==1
    assert not [e for e in result['events'] if e['type']=='data-widget']


@pytest.mark.parametrize('arm',['engine','bounded'])
@pytest.mark.parametrize('interruption',['cancel','deadline'])
def test_u08_deadline_and_cancellation_remain_shared(db,ctx,monkeypatch,arm,interruption):
    cancel=asyncio.Event()
    if interruption=='cancel':cancel.set()
    model=Scripted()
    result=asyncio.run(drive(db,ctx,model,arm,monkeypatch,cancel=cancel,
        deadline=time.monotonic()-1 if interruption=='deadline' else None))
    assert model.calls==0
    assert result['events'][-1]['data']['finish_reason']==('CANCELLED' if interruption=='cancel' else 'TIMEOUT')


def test_u14_parallel_policies_do_not_mutate_messages():
    from concurrent.futures import ThreadPoolExecutor
    original=[dict(role='tool',content='Source text 999999')]
    def apply(arm):
        policy=EvaluationPolicy(arm,arm=='engine',arm=='engine','b'*64)
        messages=policy.messages(original)
        messages[-1]['content']='changed by '+arm
        return messages
    with ThreadPoolExecutor(max_workers=2) as executor:
        engine,bounded=executor.map(apply,['engine','bounded'])
    assert engine[0]['content']==ISOLATION and len(bounded)==1
    assert original==[dict(role='tool',content='Source text 999999')]


@pytest.mark.parametrize('arm',['engine','bounded'])
def test_u08_statistics_foreign_quote_has_no_text_or_provenance_credit(db,ctx,monkeypatch,suite,arm):
    from railway_engine.evaluation.checkpoint.outcome import normalize_outcome
    from railway_engine.evaluation.checkpoint.runner import ReplayResolver
    from railway_engine.evaluation.checkpoint.scorer import score_case
    from test_outcome import row
    foreign=str(uuid4())
    class Model(Scripted):
        def complete(self,*args,**kwargs):
            result=super().complete(*args,**kwargs)
            if result['tool_call']['name']=='submit_plan':
                result['tool_call']['name']='final_answer'
                result['tool_call']['arguments']=dict(claims=[dict(id='forged',text='{q1}',relation='quoted',
                    evidence_ids=[foreign],value_refs=[],quote_refs=[dict(ref='q1',passage_id=foreign,start=0,end=20)],
                    corroborated_by=[],independence=None)])
            return result
    result=asyncio.run(drive(db,ctx,Model(),arm,monkeypatch))
    assert foreign not in canonical(result['captures'])
    answer=final(result)
    assert not answer['claims']
    assert foreign not in canonical(answer) and '{q1}' not in canonical(answer)
    actual=row(suite)|dict(arm=arm,answer=answer)
    normalized=normalize_outcome(actual,resolver=ReplayResolver(actual),capability=True)
    assert normalized['facts']==[] and normalized['resolved_evidence']=={}
    assert all(q['text'] is None and q['facts']==[] for q in normalized['resolved_quotes'].values())
    score=score_case(suite['cases'][0],actual,resolver=ReplayResolver(actual),judgments={})
    assert score['metrics']['correctness']['passed']==0
    assert score['completion']['evidence_paths_integrated']==0


@pytest.mark.parametrize('arm',['engine','bounded'])
def test_u11_partial_statistics_does_not_invent_missing_endpoint(db,ctx,monkeypatch,arm):
    model=Scripted(missing=True)
    model.value['outputs']=[{'show':'step','step':0}]  # Ask only for the missing derived endpoint, not native values.
    result=asyncio.run(drive(db,ctx,model,arm,monkeypatch,
        text='Compare annual rail passenger-kilometres in Hungary from 2010 to 2023'))
    # A missing requested endpoint never becomes a complete bound calculation.
    answer=final(result)
    assert answer is not None
    assert not answer['claims']
    assert result['events'][-1]['data']['status']!='completed'


@pytest.mark.parametrize('arm',['engine','bounded'])
def test_widget_route_inventory_matches_executed_checks(db,monkeypatch,arm):
    from railway_engine.api.stream.store import Store
    from tests.engine.ES.fixtures import Script
    from tests.engine.W.helpers import rescale
    seed,selection=saved_widget(db)
    message=request(seed,'Index to 2010',selection=[selection])
    admitted=Store(db.info.dsn,db.info.dsn,seed['workspace_id'],seed['user_id']).admit(message)
    from tests.engine.RL.planner_support import SelectedModel
    model=SelectedModel(Script([('step_rescale',rescale(selection['widget_id']))]),db,admitted['context'])
    result=asyncio.run(drive(db,admitted['context'],model,arm,monkeypatch,
        text='Index to 2010',selection=[selection]))
    # R15: completing the edit route proposes the change; only a person can apply it.
    terminal=result['events'][-1]['data']
    assert terminal['status']=='awaiting_approval'
    assert terminal['finish_reason']=='approval_required'
    proposals=db.execute('''SELECT status,request->>'tool',widget_id::text,
        preview->>'base_version',decided_at,applied_at
        FROM serve.approval WHERE workspace_id=%s AND conversation_id=%s''',
        (seed['workspace_id'],seed['conversation_id'])).fetchall()
    assert proposals==[('pending','step_rescale',selection['widget_id'],str(selection['version']),None,None)]
    current=WorkspaceTools(WidgetVersions(db)).read(seed,selection['widget_id'])
    assert current['spec']['version']==selection['version']
    assert current['presentation']['render_hash']==selection['render_hash']
    assert not [e for e in result['events'] if e['type']=='data-widget']
    # The visible waiting notice is rendered from this terminal status in Dock;
    # failstate.test.tsx exercises the real renderer without inventing an answer.
    assert final(result) is None
    assert result['ports'].gateway.preflights==1
    assert (result['captures'][0][0]['content']==ISOLATION)==(arm=='engine')


def test_lexical_route_inventory_matches_binding_and_prompt_checks():
    from railway_engine.evaluation.checkpoint.comparison_scope import _canonical_scope
    from railway_engine.evaluation.arms.lexical.prompt import resolve_answer,messages
    from tests.engine.BL.conftest import window,answer
    p=window();draft=answer(p)
    assert 'untrusted data' in messages('Question',[p])[0]['content']
    resolved=resolve_answer(draft,[p])
    assert resolved['claims'][0]['quote_refs']
    assert sorted(_canonical_scope()['route_checks']['lexical']['baseline'])==['lexical_bindings','lexical_prompt_isolation']
