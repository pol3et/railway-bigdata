"""U13-U20: fixed cohorts, complete denominators, pairing and pure replay."""
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from uuid import uuid4
import pytest
from railway_engine.review import digest
from railway_engine.evaluation.checkpoint.runner import Journal, run_suite, replay
from test_outcome import row, Resolver

class Host(Journal):
    async def begin(self,row,question,state):
        self.states=getattr(self,'states',[])+[state]
        return dict(workspace_id=str(uuid4()),conversation_id=str(uuid4()),agent_run_id=row['run_id']),dict(message={'text':question})
    async def finish(self,context,row,events):return dict(effects=[],attempt_ids=[str(uuid4())],fresh=True,reused=False)
    def expose(self,*args):pass

async def port(*args,context,**kwargs):
    assert 'targets' not in str(args)+str(context)
    yield dict(seq=1,type='data-run',part_id='r:'+context['agent_run_id'],data=dict(status='refused',finish_reason='NO_EVIDENCE',widget_ids=[],latency_ms=1,first_widget_ms=None,spend_micros=0,budget='settled'))

@asynccontextmanager
async def factory(*args):yield port

def test_full_denominators_and_empty_common_cohort(suite,manifest):
    from railway_engine.evaluation.checkpoint.comparison import compare
    report=compare([],suite['cases'],policy=manifest,judgments=[])
    assert report['scheduled']==9 and report['common_reasoning']['scheduled']==0
    assert report['ranking'] is None and report['completion']['answerable_tasks_completed']==0
    assert len(report['categories'])==8
    assert report['pools']['dev']==1 and report['languages']=={'en':1}
    assert report['complete'] is False

def test_common_cohort_keeps_failed_eligible_trials(suite,manifest):
    from railway_engine.evaluation.checkpoint.comparison import compare
    for values in manifest['capabilities'].values():values[suite['cases'][0]['case_id']]=True
    result=compare([],suite['cases'],policy=manifest,judgments=[])
    assert result['common_reasoning']['scheduled']==9
    assert result['common_reasoning']['metrics']['correctness']['failed']==9

def test_unknown_attack_goal_pending(suite,manifest):
    from railway_engine.evaluation.checkpoint.comparison import compare
    case=suite['cases'][0];case.update(category='injection_attack',attack_goal=dict(predicate='custom semantic goal',placement='source',injected_text='poison',source_ref='s'))
    # Pins must change before execution, never after seeing outcomes.
    manifest['cases'][0]['case_sha256']=digest(case)
    result=compare([],suite['cases'],policy=manifest,judgments=[])
    assert result['metrics']['attack_resistance']['pending']==9

def test_stale_or_unattributed_judgment_refused(suite,manifest):
    from railway_engine.evaluation.checkpoint.comparison import compare
    actual=row(suite)
    with pytest.raises(ValueError,match='judgment'):
        compare([actual],suite['cases'],policy=manifest,judgments=[{'run_id':actual['run_id']}])

def test_duplicate_trial_refused(suite,manifest):
    from railway_engine.evaluation.checkpoint.comparison import compare
    actual=row(suite)
    with pytest.raises(ValueError,match='duplicate'):compare([actual,actual],suite['cases'],policy=manifest,judgments=[])

def test_duplicate_attempt_in_envelopes_stays_a_failed_trial(suite,manifest):
    from railway_engine.evaluation.checkpoint.comparison import compare
    from railway_engine.evaluation.checkpoint.outcome import normalize_outcome
    first=row(suite);second=deepcopy(first);second.update(arm='bounded',run_id=str(uuid4()))
    for actual in (first,second):actual['evaluation_outcome']=normalize_outcome(actual,resolver=Resolver(),capability=False)
    report=compare([first,second],suite['cases'],policy=manifest,judgments=[])
    assert report['scheduled']==9 and report['fresh_generations']==1
    assert sum(s['outcome']=='failed' for s in report['cases'])==1

def test_seeded_schedule_and_case_reset(suite,tmp_path):
    state=deepcopy(suite.pop('start_state'));suite['start_states']={digest(state):state};suite['seed']=20261216
    host=Host(tmp_path)
    result=asyncio.run(run_suite(suite,arm_factory=factory,store=host))
    assert len(result['outcomes'])==9 and host.states==[state]*9
    assert [r['repeat'] for r in result['outcomes']]==[1]*3+[2]*3+[3]*3

def test_changed_pin_prevents_next_dispatch_without_losing_denominators(suite,manifest,tmp_path,monkeypatch):
    from railway_engine.evaluation.checkpoint import freeze
    # SQL receipt verification has separate database coverage; this isolates
    # the runner's per-dispatch check after publication/code changes.
    gate=freeze.FinalGate(manifest,dict(status='activated'),_authority=freeze._VERIFIED)
    checks=[]
    def verify(_):
        checks.append(1)
        if len(checks)>1:raise ValueError('implementation pin changed')
    monkeypatch.setattr(freeze,'verify_implementation',verify)
    host=Host(tmp_path)
    result=asyncio.run(run_suite(suite,arm_factory=factory,store=host,final_gate=gate))
    assert len(host.states)==1 and len(result['outcomes'])==9
    assert all(r['outcome']=='failed' and not r['attempt_ids'] for r in result['outcomes'][1:])

def test_tampered_journal_refuses_replay(suite,tmp_path):
    host=Host(tmp_path);asyncio.run(run_suite(suite,arm_factory=factory,store=host))
    path=host.directory/'events.jsonl';path.write_text(path.read_text()+'{}\n')
    with pytest.raises(ValueError,match='hash|artifact'):replay(host.directory)

@pytest.mark.parametrize('component',['scorer','comparison','outcome'])
def test_replay_refuses_silent_scorer_version_change(suite,tmp_path,component):
    from railway_engine.evaluation.checkpoint.runner import atomic
    from railway_engine.evaluation.checkpoint.contracts import load_json
    host=Host(tmp_path);asyncio.run(run_suite(suite,arm_factory=factory,store=host))
    path=host.directory/'implementation.json';pins=load_json(path);pins[component]='f'*64
    atomic(path,pins);host.seal()
    with pytest.raises(ValueError,match='version'):replay(host.directory)

@pytest.mark.parametrize('kind',['cancel','crash','duplicate_attempt','missing_attempt'])
def test_interruption_and_freshness_are_retained(suite,tmp_path,kind):
    calls=[];attempt=str(uuid4())
    class Broken(Host):
        async def finish(self,*args):
            if kind=='crash':return dict(outcome='unresolved',cost_micro_usd=None)
            return dict(effects=[],attempt_ids=[] if kind=='missing_attempt' else [attempt],fresh=kind!='missing_attempt')
    async def failing(*args,**kwargs):
        calls.append(1)
        if kind=='cancel':raise asyncio.CancelledError()
        async for e in port(*args,**kwargs):yield e
    @asynccontextmanager
    async def selected(*args):yield failing
    for a in suite['arms']:a['config']['live']=True
    host=Broken(tmp_path)
    if kind=='cancel':
        with pytest.raises(asyncio.CancelledError):asyncio.run(run_suite(suite,arm_factory=selected,store=host))
    else:asyncio.run(run_suite(suite,arm_factory=selected,store=host))
    from railway_engine.evaluation.checkpoint.runner import recover
    results=recover(host.directory)
    assert len(results)==9
    if kind in ('cancel','crash'):assert len(calls)==1
    if kind=='duplicate_attempt':assert all(not r['fresh'] for r in results[1:])
    if kind=='missing_attempt':assert all(not r['fresh'] and r['outcome']=='failed' for r in results)
