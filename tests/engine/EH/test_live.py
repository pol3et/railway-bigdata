"""Explicit live admission. Opt-in smoke fails on absent prerequisites."""
import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
import pytest
from test_runner import suite


def live_suite(truth):
    s=suite(truth);s['arms'][0]['model']='gpt-6-luna';return s


def configuration(tmp_path,monkeypatch):
    from railway_engine.models import composition
    env={name:'postgresql://role@localhost/rail_eval_fixture' for name in ('RAIL_EVAL_API_DATABASE_URL','RAIL_EVAL_EVIDENCE_DATABASE_URL','RAIL_EVAL_DATABASE_URL','RAIL_API_DATABASE_URL','RAIL_EVIDENCE_DATABASE_URL','RAIL_WORKSPACE_DATABASE_URL')}
    env.update(RAIL_HOSTED_ENV_FILE='/synthetic/not-a-real-credential-file',RAIL_MODEL_SOURCE_ID='source',RAIL_RAW_ROOT='/external/raw',RAIL_EVIDENCE_URL='http://evidence:8001',RAIL_WORKSPACE_URL='http://workspace:8002',RAIL_HOSTED_MODEL='gpt-6-luna',RAIL_HOSTED_REASONING_EFFORT='low')
    monkeypatch.setattr(composition,'load_profile_environment',lambda name,environ:dict(environ,RAIL_HOSTED_API_KEY='synthetic-unit-test'))
    profile=composition.resolve_profile(env,profile_name='hosted')
    record=dict(composition.profile_identity(profile),schema_version=2,identity_sha256=composition.identity_sha256(profile),
        qualified_at='2026-11-01T00:00:00Z',measurements=[],limitation='Synthetic unit test only',
        outcomes=dict(tool_calling=True,named_tool_choice=True,forced_final=True,forced_route=True,usage_fields=True,input_token_upper_bound=262144,concurrency=1))
    path=tmp_path/'qualification.json';path.write_text(json.dumps(record))
    return path,env

@pytest.mark.parametrize('total,run',[(0,1),(200001,1),(200000,200001),(None,1000),(-1,-1)])
def test_live_budget_never_defaults_or_exceeds_lane_cap(truth,tmp_path,total,run,monkeypatch):
    from railway_engine.evaluation.checkpoint.live import preflight
    path,env=configuration(tmp_path,monkeypatch)
    with pytest.raises(ValueError,match='budget'):preflight(live_suite(truth),profile='hosted',budget=total,run_budget=run,qualification=path,environ=env)


def test_explicit_options_no_process_mutation(truth,tmp_path,monkeypatch):
    from railway_engine.evaluation.checkpoint.live import preflight
    path,env=configuration(tmp_path,monkeypatch);env['RAIL_COURSE_MODEL']='unselected'
    before=dict(os.environ)
    config=preflight(live_suite(truth),profile='hosted',budget=200000,run_budget=20000,qualification=path,environ=env)
    options=config.options_for(dict(experiment_id='x',case_id='c',case_version=1,arm='engine',repeat=1))
    assert options.profile_name=='hosted' and options.budget_limits['scope_cap_micro_usd']==200000
    assert options.request_namespace!=config.options_for(dict(experiment_id='x',case_id='c',case_version=1,arm='engine',repeat=2)).request_namespace
    assert dict(os.environ)==before
    with pytest.raises(TypeError):options.budget_limits['scope_cap_micro_usd']=999999


@pytest.mark.parametrize('name',['RAIL_HOSTED_ENV_FILE','RAIL_EVIDENCE_URL','RAIL_MODEL_SOURCE_ID'])
def test_missing_live_configuration_refuses_before_call(truth,tmp_path,name,monkeypatch):
    from railway_engine.evaluation.checkpoint.live import preflight
    path,env=configuration(tmp_path,monkeypatch);env.pop(name)
    with pytest.raises(RuntimeError):preflight(live_suite(truth),profile='hosted',budget=100000,run_budget=10000,qualification=path,environ=env)


def test_production_or_crossed_database_refused(truth,tmp_path,monkeypatch):
    from railway_engine.evaluation.checkpoint.live import preflight
    path,env=configuration(tmp_path,monkeypatch);env['RAIL_WORKSPACE_DATABASE_URL']='postgresql://role@localhost/production'
    with pytest.raises(ValueError,match='database'):preflight(live_suite(truth),profile='hosted',budget=100000,run_budget=10000,qualification=path,environ=env)


def test_wrong_qualification_refused(truth,tmp_path,monkeypatch):
    from railway_engine.evaluation.checkpoint.live import preflight
    path,env=configuration(tmp_path,monkeypatch);d=json.loads(path.read_text());d['model_id']='other';path.write_text(json.dumps(d))
    with pytest.raises(RuntimeError,match='qualification'):preflight(live_suite(truth),profile='hosted',budget=100000,run_budget=10000,qualification=path,environ=env)


def test_runtime_includes_trial_identity_in_gateway_prompt():
    from railway_engine.runtime.loop.ports import ModelOptions, Ports
    import time
    captured=[]
    class Gateway:
        def complete(self,*args,**kwargs):captured.append(kwargs);return {}
    options=ModelOptions('hosted',Path('/public/qualification'),{'budget_scope':'test','scope_cap_micro_usd':1000,'run_cap_micro_usd':1000},'trial-digest')
    ports=Ports(None,None,None,Gateway(),evidence_url='',workspace_url='',cancel=asyncio.Event(),deadline=time.monotonic()+20,model_options=options)
    asyncio.run(ports.complete([],[],{'agent_run_id':'run'},1))
    assert 'trial-digest' in captured[0]['prompt_version']
    assert captured[0]['reuse'] is False


@pytest.mark.skipif(os.environ.get('RAIL_EVAL_LIVE')!='1',reason='explicit live opt-in required')
def test_authorized_live_smoke():
    required=['RAIL_EVAL_RETURN','RAIL_EVAL_SUITE','RAIL_EVAL_BUDGET_MICRO_USD','RAIL_EVAL_RUN_BUDGET_MICRO_USD','RAIL_MODEL_QUALIFICATION','RAIL_HOSTED_ENV_FILE']
    missing=[k for k in required if not os.environ.get(k)]
    assert not missing,'Missing authorized live prerequisites: '+', '.join(missing)
    from railway_engine.evaluation.checkpoint.cli import main
    from railway_engine.evaluation.checkpoint.contracts import load_json
    s=load_json(Path(os.environ['RAIL_EVAL_SUITE']))
    assert len(s['cases'])==2 and s['repeats']==1, 'one two-exposed-case smoke only'
    assert all(c['set_role'] in ('development','promotion_check') and c['human_confirmed'] for c in s['cases'])
    assert main(['import','--return',os.environ['RAIL_EVAL_RETURN']])==0
    assert main(['run','--suite',os.environ['RAIL_EVAL_SUITE'],'--runtime','suite','--live','--model-profile','hosted','--budget-micro-usd',os.environ['RAIL_EVAL_BUDGET_MICRO_USD'],'--run-budget-micro-usd',os.environ['RAIL_EVAL_RUN_BUDGET_MICRO_USD'],'--qualification',os.environ['RAIL_MODEL_QUALIFICATION'],'--out','output/checkpoint/eval-close'])==0


def test_cli_live_reaches_preflight_without_reading_keys(truth,tmp_path,monkeypatch):
    from railway_engine.evaluation.checkpoint.cli import main
    path=tmp_path/'suite.json';path.write_text(json.dumps(live_suite(truth)))
    for name in ('RAIL_MODEL_SOURCE_ID','RAIL_HOSTED_ENV_FILE'):monkeypatch.delenv(name,raising=False)
    assert main(['run','--suite',str(path),'--runtime','suite','--live','--model-profile','hosted','--budget-micro-usd','200000','--run-budget-micro-usd','10000','--qualification',str(tmp_path/'missing'),'--out',str(tmp_path/'out')])==78


def test_cli_single_arm_never_silently_filters(truth,tmp_path):
    from railway_engine.evaluation.checkpoint.cli import main
    s=live_suite(truth);s['arms'].append(dict(id='lexical',config={'live':False},model='synthetic'))
    path=tmp_path/'suite.json';path.write_text(json.dumps(s))
    assert main(['run','--suite',str(path),'--runtime','engine','--out',str(tmp_path/'out')])==2


def test_suite_model_must_match_qualified_profile(truth,tmp_path,monkeypatch):
    from railway_engine.evaluation.checkpoint.live import preflight
    path,env=configuration(tmp_path,monkeypatch);s=live_suite(truth);s['arms'][0]['model']='other-model'
    with pytest.raises(ValueError,match='suite model'):preflight(s,profile='hosted',budget=100000,run_budget=10000,qualification=path,environ=env)


@pytest.mark.parametrize('display',['excerpt','link_only'])
def test_lexical_source_export_preserves_unavailable_passages(display):
    pytest.importorskip('railway_engine.evaluation.arms.lexical')
    from tests.engine.F.test_search import passage
    from railway_engine.evaluation.checkpoint.runtime_adapter import lexical_pins
    from railway_engine.review import canonical
    row=passage(1,'Railway audit',display=display)
    for key in ('id','reading_id','evidence_id','document_id'):row[key]=str(row[key])
    row.update(artifact_sha256='a'*64,source_id='00000000-0000-4000-8000-000000000001',
        title='Synthetic audit',publisher='Test',edition_ref='00000000-0000-4000-8000-000000000002',
        known_from='2026-11-01T00:00:00+00:00',publisher_url='https://example.invalid/a.pdf')
    entry=dict(passage_id=row['id'],record_id=None,reading_id=row['reading_id'],evidence_id=row['evidence_id'],artifact_sha256=row['artifact_sha256'],locator=canonical(row['selector']))
    class Evidence:
        def execute(self,*args):return self
        def fetchone(self):return [ [row] ]
    store=SimpleNamespace(entries={row['id']:entry},suite={'corpus':{'entries':[entry]}},evidence=Evidence())
    pins=lexical_pins(store)
    assert pins.passage_ids==(row['id'],)
    assert pins.sources[row['evidence_id']]['display']==display
    assert pins.sources[row['evidence_id']]['locator']['selector']==row['selector']


def test_lexical_widget_state_is_explicitly_unsupported():
    from railway_engine.evaluation.checkpoint.runtime_adapter import make_live_factory
    from railway_engine.evaluation.checkpoint.reset import ResetUnsupported
    store=SimpleNamespace(suite={'start_state':{'widgets':[{'alias':'seed'}],'history':[]}})
    factory=make_live_factory(None,store)
    async def run():
        async with factory('lexical',{},{}):raise AssertionError('must not dispatch')
    with pytest.raises(ResetUnsupported):asyncio.run(run())


def test_lexical_pins_are_verified_before_serving_admission(monkeypatch):
    from contextlib import nullcontext
    from railway_engine.evaluation.checkpoint import runtime_adapter
    order=[];pins=object()
    class Serving:
        def append_message(self,*args):order.append('message');return {'id':'message'}
        def start_run(self,*args):order.append('run')
    store=SimpleNamespace(api=SimpleNamespace(transaction=nullcontext),serving=Serving(),
        current_state={'history':[],'widgets':[]},reports={'conversation':'report'})
    def verify(current):
        assert current is store
        order.append('pins');return pins
    monkeypatch.setattr(runtime_adapter,'lexical_pins',verify)
    row=dict(arm='lexical',run_id='trial',request_id='request')
    runtime_adapter.EngineStore.start_run(store,{'conversation_id':'conversation'},row,'Synthetic question')
    assert order==['pins','message','run']
    assert store.lexical_trial_pins==('trial',pins)


@pytest.mark.parametrize('prepared',[None,('other-trial',object())])
def test_lexical_factory_requires_this_trials_prepared_pins(monkeypatch,prepared):
    from railway_engine.evaluation.checkpoint import runtime_adapter
    store=SimpleNamespace(suite={},current_state={'history':[],'widgets':[]},lexical_trial_pins=prepared)
    def forbidden(*args):raise AssertionError('metadata validation after lease attachment')
    monkeypatch.setattr(runtime_adapter,'lexical_pins',forbidden)
    async def run():
        async with runtime_adapter.make_live_factory(None,store)('lexical',{}, {'agent_run_id':'trial'}):
            raise AssertionError('must not dispatch')
    with pytest.raises(ValueError,match='prepared pins'):asyncio.run(run())


@pytest.mark.parametrize('missing',['railway_engine.models.composition','railway_engine.evaluation.arms.lexical'])
def test_missing_shared_live_dependency_refuses_before_connection(monkeypatch,missing):
    from railway_engine.evaluation.checkpoint import live
    monkeypatch.setattr(live,'find_spec',lambda name:None if name==missing else object(),raising=False)
    with pytest.raises(RuntimeError,match='dependency'):
        live.require_dependencies({'arms':[{'id':'engine'},{'id':'lexical'}]})


@pytest.mark.parametrize('field,value',[('schema_version',1),('endpoint_sha256','f'*64),('identity_sha256','f'*64)])
def test_preflight_uses_shared_qualification_identity(truth,tmp_path,monkeypatch,field,value):
    from railway_engine.evaluation.checkpoint.live import preflight
    path,env=configuration(tmp_path,monkeypatch);record=json.loads(path.read_text());record[field]=value;path.write_text(json.dumps(record))
    with pytest.raises(RuntimeError,match='qualification'):
        preflight(live_suite(truth),profile='hosted',budget=100000,run_budget=10000,qualification=path,environ=env)
