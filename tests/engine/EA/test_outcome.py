"""U6-U9: common exact facts, failure provenance and state effects."""
from copy import deepcopy
from uuid import uuid4
import pytest
from railway_engine.review import canonical, digest

def row(suite):
    case=suite['cases'][0]
    return dict(schema_version='railway-evaluation-run-v1',experiment_id=suite['experiment_id'],case_id=case['case_id'],case_version=1,
        arm='engine',repeat=1,run_id=str(uuid4()),request_id=str(uuid4()),started_at='2026-11-16T00:00:00Z',finished_at='2026-11-16T00:00:01Z',
        outcome='completed',attempt_ids=[str(uuid4())],fresh=True,reused=False,corpus_sha256=case['corpus_sha256'],
        start_state_sha256=case['start_state_sha256'],config_sha256='a'*64,scorer_sha256='b'*64,latency_ms=1,cost_micro_usd=0,reason=None,
        effects=[],answer=dict(status='completed',reason=None,answer_type='key_number',claims=[dict(id='c',text='Value {v1}.',relation='observed',
        evidence_ids=['00000000-0000-4000-8000-000000000001'],value_refs=[dict(ref='v1',handle='h',row_id='r',column='value')],
        quote_refs=[],corroborated_by=[],independence=None)],verdicts=[],coverage=[],widget_refs=[],limitations=[],question=None,next_actions=[]))

class Resolver:
    # Explicit independent synthetic evidence; never assembled from expected targets.
    def __init__(self):
        self.fact=dict(kind='decimal',subject_id='00000000-0000-4000-8000-000000000001',measure_id='rail.passenger_km',period='2023',unit='MIO_PKM',value='12.50',
            provenance=[dict(record_id='00000000-0000-4000-8000-000000000001',passage_id=None,evidence_id='00000000-0000-4000-8000-000000000001',locator='/value')])
    def value(self,ref):return deepcopy(self.fact)
    def evidence(self,ident):return deepcopy(self.fact['provenance'][0])
    def quote(self,ref):return [deepcopy(self.fact)]
    def quote_text(self,ref):return dict(text='12.50',passage_id=ref['passage_id'],start=ref['start'],end=ref['end'],offset_unit='unicode_code_point')

def test_equivalent_bindings_have_same_facts(suite):
    from railway_engine.evaluation.checkpoint.outcome import normalize_outcome
    a=row(suite);b=deepcopy(a);claim=b['answer']['claims'][0]
    claim.update(value_refs=[],text='Value {q1}.',quote_refs=[dict(ref='q1',passage_id='00000000-0000-4000-8000-000000000001',start=0,end=5)])
    first=normalize_outcome(a,resolver=Resolver(),capability=True)
    second=normalize_outcome(b,resolver=Resolver(),capability=True)
    assert first['facts']==second['facts']
    assert first['answer_sha256']==digest(a['answer'])
    assert next(iter(second['resolved_quotes'].values()))['text']=='12.50'

@pytest.mark.parametrize('missing',['unit','period','subject_id'])
def test_incomplete_facts_not_inferred(suite,missing):
    from railway_engine.evaluation.checkpoint.outcome import normalize_outcome
    r=Resolver();r.fact[missing]=None
    result=normalize_outcome(row(suite),resolver=r,capability=True)
    assert result['facts']==[]
    assert result['failure_stage']=='BOUND_TARGET_UNAVAILABLE'

def test_unbound_quote_retains_exact_text(suite):
    from railway_engine.evaluation.checkpoint.outcome import normalize_outcome
    class Unbound(Resolver):
        def quote(self,ref):return []
    a=row(suite);a['answer']['claims'][0].update(value_refs=[],quote_refs=[dict(ref='q1',passage_id='00000000-0000-4000-8000-000000000001',start=0,end=5)])
    result=normalize_outcome(a,resolver=Unbound(),capability=False)
    assert result['facts']==[] and result['failure_stage']=='BOUND_TARGET_UNAVAILABLE'
    assert next(iter(result['resolved_quotes'].values()))['text']=='12.50'

@pytest.mark.parametrize('key,value',[('value','-12.50'),('unit','EUR'),('subject_id','00000000-0000-4000-8000-000000000099')])
def test_common_adapter_does_not_correct_wrong_facts(suite,key,value):
    from railway_engine.evaluation.checkpoint.outcome import normalize_outcome, OutcomeResolver
    from railway_engine.evaluation.checkpoint.scorer import score_case
    r=Resolver();r.fact[key]=value;a=row(suite)
    envelope=normalize_outcome(a,resolver=r,capability=True)
    scored=score_case(suite['cases'][0],a,resolver=OutcomeResolver(envelope),judgments={})
    assert scored['metrics']['correctness']['failed']==1

def test_exact_codepoint_quotes_cannot_import_gold(suite):
    from railway_engine.evaluation.checkpoint.outcome import FrozenResolver
    entry=dict(record_id=None,passage_id='p',evidence_id='e',locator='page:1',content=canonical(dict(text='A🚆12.50Z')))
    resolver=FrozenResolver([entry])
    ref=dict(passage_id='p',start=2,end=7)
    assert resolver.quote_text(ref)['text']=='12.50'
    assert resolver.quote(ref)==[]
    with pytest.raises(ValueError):resolver.quote_text(dict(ref,end=100))
