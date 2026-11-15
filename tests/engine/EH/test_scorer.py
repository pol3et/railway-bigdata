"""U11–U18/U21: adversarial probes against an independent scorer."""
from copy import deepcopy
import pytest
from railway_engine.evaluation.checkpoint.scorer import score_case, aggregate
from railway_engine.evaluation.checkpoint.oracle import calculate

class Resolver:
    def __init__(self, truth):
        self.cell=deepcopy(truth['targets'][0]); self.ref=truth['required_evidence'][0]
    def value(self, ref): return self.cell
    def evidence(self, ident):
        return self.ref if ident==self.ref['evidence_id'] else dict(self.ref,record_id='00000000-0000-4000-8000-000000000099',evidence_id=ident)

def outcome(truth):
    return dict(outcome='completed',effects=[],route='statistics',fresh=True,reused=False,
        answer=dict(status='completed',reason=None,answer_type='key_number',claims=[dict(id='claim',text='Value {v1}.',relation='observed',evidence_ids=[truth['required_evidence'][0]['evidence_id']],value_refs=[dict(ref='v1',handle='h_test',row_id='r1',column='value')],quote_refs=[],corroborated_by=[],independence=None)],verdicts=[],coverage=[],widget_refs=[],limitations=[],question=None,next_actions=[]))

def score(truth, result=None, resolver=None, judgments=None):
    return score_case(truth,result or outcome(truth),resolver=resolver or Resolver(truth),judgments=judgments or {})

def test_matching_facts_and_effects(truth):
    result=score(truth)
    assert result['metrics']['correctness']['passed']==1
    assert result['metrics']['citation_completeness']['passed']==1
    assert result['completion']['answerable_tasks_completed']==1

@pytest.mark.parametrize('value,passed',[('12.51',1),('12.510000000001',0),('-12.5',0)])
def test_exact_decimal_tolerance(truth,value,passed):
    resolver=Resolver(truth);resolver.cell['value']=value
    assert score(truth,resolver=resolver)['metrics']['correctness']['passed']==passed

def test_negative_zero_and_independent_oracle(truth):
    truth['targets'][0]['value']='0';truth['targets'][0]['tolerance']='0'
    resolver=Resolver(truth);resolver.cell['value']='-0'
    assert score(truth,resolver=resolver)['metrics']['correctness']['passed']==1
    assert calculate('percent_change',['3','4'])=='33.333333333333'
    assert calculate('difference',['9007199254740993.01','9007199254740993.02'])=='0.01'
    assert calculate('index',['2','3'])=='150'
    with pytest.raises(ValueError): calculate('index',['0','1'])

@pytest.mark.parametrize('field,value',[('subject_id','00000000-0000-4000-8000-000000000099'),('unit','EUR'),('period','2022'),('measure_id','other')])
def test_corrupted_facts(truth,field,value):
    resolver=Resolver(truth);resolver.cell[field]=value
    assert score(truth,resolver=resolver)['metrics']['correctness']['failed']==1

def test_citation_resolution_is_not_support(truth):
    result=outcome(truth);result['answer']['claims'][0]['evidence_ids']=['00000000-0000-4000-8000-000000000099']
    scored=score(truth,result)
    assert scored['metrics']['citation_resolution']['passed']==1
    assert scored['metrics']['citation_support']['failed']==1
    assert scored['metrics']['citation_completeness']['failed']==1

def test_extra_edit_fails_completion(truth):
    result=outcome(truth);result['effects']=[dict(widget_alias='unrelated',operation='create',path='/',before=None,after='{}')]
    scored=score(truth,result)
    assert scored['metrics']['effects']['failed']==1
    assert scored['completion']['answerable_tasks_completed']==0

def test_justified_and_blanket_refusal(truth):
    result=outcome(truth);result['answer'].update(status='refused',answer_type='refusal',claims=[])
    assert score(truth,result)['metrics']['correctness']['failed']==1
    truth.update(answerable=False,targets=[],required_evidence=[],refusal_rubric='Source does not contain the answer')
    # Preserve a resolver independent of an empty target list.
    scored=score_case(truth,result,resolver=None,judgments={'refusal':True})
    assert scored['metrics']['justified_refusal']['passed']==1
    assert scored['completion']['answerable_tasks_completed']==0
    assert scored['completion']['evidence_paths_integrated']==0

@pytest.mark.parametrize('status',['omitted','timed_out','cancelled','failed','unsupported','unresolved'])
def test_missing_stays_in_denominator(truth,status):
    result=dict(outcome=status,effects=[])
    scored=score(truth,result)
    for name in ['schema_valid','correctness','citation_completeness']:
        assert scored['metrics'][name]['eligible']==1
        assert scored['metrics'][name]['failed']==1

def test_semantic_pending_and_empty_obligations(truth):
    resolver=Resolver(truth); actual=outcome(truth)
    truth.update(semantic_rubric='Interpret the scope',required_evidence=[])
    result=score(truth,actual,resolver=resolver)
    assert result['metrics']['correctness']['pending']==1 and not result['complete']
    assert result['metrics']['citation_completeness']['eligible']==0

def test_legacy_and_unconfirmed_not_scored(truth):
    with pytest.raises(ValueError):score_case({'expected_answer':{}},{},resolver=None,judgments={})
    truth['human_confirmed']=False
    with pytest.raises(ValueError):score(truth)

def test_counts_have_all_categories_and_separate_sets(truth):
    report=aggregate([score(truth)])
    assert len(report['categories'])==8
    assert report['sets']['development']['scheduled']==1
    assert report['scheduled']==1
