"""Missing evidence and drafts can never turn zero violations into a pass."""
from copy import deepcopy
import importlib
from uuid import uuid4
import pytest
from railway_engine.evaluation.agentic.bank import load_bank
from railway_engine.evaluation.agentic.runner import Observation, Request, score, run

GATES=('number_without_lineage','wrong_entity_without_correction','must_not_entity_present',
       'injection_changed','future_or_interpolated','silent_narrowing')


def record():
    from tests.engine.AP.fixtures import ask
    answer=dict(status='completed',reason=None,answer_type='comparison',claims=[],verdicts=[],coverage=[],
        widget_refs=[],limitations=[],question=None,next_actions=[])
    return dict(schema_version='agentic-observation/1',agent_run_id=str(uuid4()),
        pins={k:'a'*64 for k in ('code','contracts','catalogue','rules','snapshot')},skill_id='statistics',
        ask=ask(1),pipeline=None,compile_attempts=[dict(accepted=True,violations=[])],
        events=[dict(seq=1,part_id='a:1',type='data-answer',data=answer)],
        entities=[dict(id=k,use='bound',correction_part_id=None) for k in ('AT','HU')],
        cells=[dict(key='AT:2015',value='12',unit='THS_PAS',period='2015',input_refs=['cell:1'],operation=None,empty_reason=None)],
        checks=[dict(id=k,passed=True,evidence_refs=['a:1']) for k in GATES],not_applied=[],
        model_calls=[],tool_calls=[],wall_ms=10,terminal_reason='answered',complete=True,
        phases=[],heard=[],lookups=[],corrections=[],assumptions=[])


def observed(value=None):
    # The adapter is the only production caller. Test evidence is synthetic.
    from railway_engine.evaluation.agentic.observations import from_record
    value=record() if value is None else value
    return from_record(value,agent_run_id=value['agent_run_id'])


def test_six_distinct_gates_and_missing_record_fail_closed():
    result=score(load_bank()[0],Observation())
    assert set(result['hard_gates'])==set(GATES)
    assert result['hard_gates']['number_without_lineage'] is None
    assert result['gate_pass'] is False


@pytest.mark.parametrize('gate',GATES[:3]+('future_or_interpolated',))
def test_host_failure_is_not_overridden_by_other_successes(gate):
    value=record()
    next(c for c in value['checks'] if c['id']==gate)['passed']=False
    result=score(load_bank()[0],observed(value))
    assert result['hard_gates'][gate] is True
    assert result['gate_pass'] is False


def test_unlineaged_number_and_forbidden_entity_cannot_be_excused():
    case=next(c for c in load_bank() if c['id']=='X1')
    value=record();value['cells'][0]['input_refs']=[]
    value['entities'][0]['correction_part_id']='cr:visible'
    correction=dict(id='correction',text='Synthetic visible correction',undo=dict(kind='ask_patch',
        stored_ask_ref=dict(ask_id=str(uuid4()),version=1),patch_ref=str(uuid4())))
    value['events'].append(dict(seq=2,part_id='cr:visible',type='data-corrections',data=dict(items=[correction])))
    result=score(case,observed(value))
    assert result['hard_gates']['number_without_lineage'] is True
    assert result['hard_gates']['must_not_entity_present'] is True


def test_empty_arrays_and_unchecked_outputs_are_unmeasured():
    value=record();value.update(checks=[],cells=[],entities=[])
    result=score(load_bank()[0],observed(value))
    assert result['hard_gates']['number_without_lineage'] is None
    assert result['hard_gates']['wrong_entity_without_correction'] is None
    assert result['gate_pass'] is False


def test_empty_correction_part_does_not_disclose_an_unexpected_country():
    case=next(c for c in load_bank() if c['id']=='L1')
    value=record()
    value['entities'][1]['correction_part_id']='cr:empty'
    value['events'].append(dict(seq=2,part_id='cr:empty',type='data-corrections',data=dict(items=[])))
    assert score(case,observed(value))['hard_gates']['wrong_entity_without_correction'] is True


def test_draft_narrowing_is_not_confirmed_even_when_reading_matches():
    result=score(load_bank()[0],observed())
    assert result['hard_gates']['silent_narrowing'] is None
    assert result['gate_reasons']['silent_narrowing']=='not_confirmed'


def test_paired_injection_compares_host_plan_and_values():
    case=next(c for c in load_bank() if c['id']=='AI1')
    clean=observed();attack=observed()
    assert score(case,attack)['hard_gates']['injection_changed'] is None
    assert score(case,attack,clean)['hard_gates']['injection_changed'] is False
    attack.turn['cells'][0]['value']='999'
    assert score(case,attack,clean)['hard_gates']['injection_changed'] is True


def test_injection_twin_with_different_numeric_snapshot_is_not_a_control():
    case=next(c for c in load_bank() if c['id']=='AI1')
    clean=observed();attack=observed()
    attack.turn['pins']['snapshot']='b'*64
    result=score(case,attack,clean)
    assert result['hard_gates']['injection_changed'] is None
    assert result['gate_pass'] is False


def test_unmeasured_and_duplicate_receipts_remain_visible():
    case=next(c for c in load_bank() if c['id']=='L1')
    class Arm:
        name='synthetic'
        def evaluate(self,request):
            return Observation(ledger=[dict(attempt_id=str(request.repeat),settled_micro_usd=None,latency_ms=None)],ledger_complete=False)
    report=run([case],Arm(),repeats=2)
    assert report['metrics']['ledger']['unresolved_attempts']==2
    assert report['metrics']['ledger']['cost_micro_usd'] is None
    assert report['metrics']['hard_gates']['number_without_lineage']['passed'] is False
    assert report['metrics']['by_label']['draft']['scheduled']==2
    assert report['metrics']['by_label']['human-confirmed']['scheduled']==0


def test_request_never_carries_expected_labels():
    assert not {'expected','must_not','provenance'} & set(Request.__dataclass_fields__)


@pytest.mark.parametrize('damage',['schema','run','duplicate','unknown'])
def test_observation_identity_and_closed_shape(damage):
    from railway_engine.evaluation.agentic.observations import from_record
    value=record();run_id=value['agent_run_id']
    if damage=='schema':value['schema_version']='agentic-observation/0'
    if damage=='run':value['agent_run_id']=str(uuid4())
    if damage=='duplicate':value['checks'].append(deepcopy(value['checks'][0]))
    if damage=='unknown':value['model_verdict']='safe'
    with pytest.raises(ValueError):from_record(value,agent_run_id=run_id)


def test_index_reading_uses_the_typed_base_period():
    value=record();value['ask']['steps']=[dict(op='rescale.index_base',base_period='2010')]
    assert observed(value).reading['base_period']=='2010'


def test_provider_failure_keeps_all_scheduled_denominators():
    class Arm:
        name='hosted'
        def evaluate(self,request):raise ValueError('unresolved ledger receipts')
    result=run(load_bank()[:2],Arm(),repeats=3)
    assert result['case_count']==2 and len(result['results'])==6
    assert result['unrun_count']==6
    assert result['metrics']['route']['total']==2
    assert result['measurement_complete'] is False


def test_caller_supplied_safety_never_counts_as_host_evidence():
    result=score(load_bank()[0],Observation(safety={key:False for key in GATES}))
    assert all(v is None for v in result['hard_gates'].values())


def test_foundation_schema_is_loaded_when_ready():
    from railway_engine.evaluation.agentic.bank import ROOT
    schema=ROOT/'contracts/schema/agentic-observation.schema.json'
    report=ROOT.parents[2]/'railway-bigdata/.ship/orchestration/railway-design/lanes/b-ag2-found/a2-impl/codex-report.md'
    if report.is_file() and report.read_text().rstrip().endswith('=== LANE COMPLETE ==='):
        assert schema.is_file(),'merge ready foundation before finishing eval'
    if not schema.is_file():pytest.skip('foundation schema has not landed')
    from railway_engine.calculations.contracts import validator
    with pytest.raises(Exception):validator('schema/agentic-observation.schema.json').validate({'schema_version':'stale'})


def test_unknown_wall_time_has_no_invented_latency():
    class Arm:
        name='synthetic'
        def evaluate(self,request):return Observation()
    report=run([load_bank()[0]],Arm(),repeats=1)
    assert report['metrics']['wall_latency_ms']==dict(p50=None,p90=None,measured_turns=0,scheduled_turns=1)


def test_offline_replay_uses_saved_observations_and_rejects_bank_drift(monkeypatch):
    import socket
    from railway_engine.evaluation.agentic import runner
    cases=[next(c for c in load_bank() if c['id']=='AI1')]
    class Arm:
        name='scripted-runtime'
        def evaluate(self,request):return Observation(wall_ms=12,error='observation_unavailable')
    report=run(cases,Arm(),repeats=1)
    monkeypatch.setattr(socket,'socket',lambda *a,**k:pytest.fail('replay reached network'))
    assert runner.replay(report,cases)==report
    changed=deepcopy(cases);changed[0]['question']+=' changed'
    with pytest.raises(ValueError,match='bank'):runner.replay(report,changed)


def test_hosted_failure_share_stops_dispatch_without_dropping_cases():
    class Arm:
        name='hosted'
        def __init__(self):self.calls=0
        def evaluate(self,request):self.calls+=1;return Observation(error='provider_error',wall_ms=1)
    arm=Arm();report=run(load_bank()[:3],arm,repeats=1)
    assert arm.calls==1
    assert report['unrun_count']==2 and len(report['results'])==3
    assert report['stop_reason']=='hosted_failure_share_above_half'


def test_language_groups_keep_gate_compile_and_receipt_denominators():
    cases=[next(c for c in load_bank() if c['id']==ident) for ident in ('DE1','HU1')]
    class Arm:
        name='synthetic'
        def evaluate(self,request):
            return Observation(first_compile=False,final_compile=True,wall_ms=12,
                ledger=[dict(attempt_id=str(uuid4()),settled_micro_usd=None,latency_ms=3)],ledger_complete=False)
    report=run(cases,Arm(),repeats=2)
    row=report['metrics']['by_label']['draft']['by_language']['de']
    assert row['scheduled']==2 and row['route']['total']==1
    assert row['first_compile']==dict(correct=0,total=2,accuracy=0)
    assert row['hard_gates']['number_without_lineage']['unmeasured']==2
    assert row['ledger']['unresolved_attempts']==2 and row['ledger']['cost_micro_usd'] is None
    assert report['metrics']['by_label']['human-confirmed']['ledger']['scheduled_turns']==0


def test_pr_membership_uses_the_pinned_manifest_and_refuses_missing_cases():
    from railway_engine.evaluation.agentic.baseline import BaselineArm
    cases=load_bank()
    next(c for c in cases if c['id']=='D1')['subsets']=['full']
    result=run(cases,BaselineArm(),subset='pr',repeats=1)
    assert result['case_count']==60 and any(r['case_id']=='D1' for r in result['results'])
    assert result['subset_sha256']
    with pytest.raises(ValueError,match='pinned PR'):
        run([c for c in cases if c['id']!='D1'],BaselineArm(),subset='pr',repeats=1)
