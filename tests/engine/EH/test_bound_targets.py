"""Close U1–U6: binding parity, coverage and claim-local provenance."""
from copy import deepcopy
import pytest
from test_scorer import outcome, Resolver
from railway_engine.evaluation.checkpoint.scorer import score_case, aggregate

class BoundResolver(Resolver):
    def value(self, ref):
        return dict(self.cell, provenance=[self.ref])
    def quote(self, ref):
        return [dict(self.cell, provenance=[self.ref])]

def quoted(truth):
    result=outcome(truth);result['arm']='lexical'
    result['answer']['claims'][0].update(text='Value {q1}.',relation='quoted',value_refs=[],
        quote_refs=[dict(ref='q1',passage_id=truth['required_evidence'][0]['evidence_id'],start=0,end=5)])
    return result

def score(truth,result,resolver):
    return score_case(truth,result,resolver=resolver,judgments={})

def test_typed_quote_and_value_binding_parity(truth):
    resolver=BoundResolver(truth)
    assert score(truth,quoted(truth),resolver)['metrics']['correctness']['passed']==1
    assert score(truth,outcome(truth),resolver)['metrics']['correctness']['passed']==1

def test_quote_without_typed_cell_is_coverage_failure(truth):
    result=score(truth,quoted(truth),Resolver(truth))
    assert result['task_coverage']['status']=='BOUND_TARGET_UNAVAILABLE'
    assert result['metrics']['correctness']==dict(passed=0,failed=1,pending=0,eligible=1)
    report=aggregate([result])
    assert report['arms']['lexical']['task_coverage']['unsupported']==1

def test_missing_engine_binding_is_failure_not_coverage_exemption(truth):
    result=outcome(truth);result['arm']='engine';result['answer']['claims'][0]['value_refs']=[]
    assert score(truth,result,BoundResolver(truth))['task_coverage']['status']=='FAILED'

@pytest.mark.parametrize('field,value',[('value','-12.50'),('unit','EUR'),('period','2022'),('subject_id','foreign')])
def test_corrupt_typed_quote_fails(truth,field,value):
    resolver=BoundResolver(truth);resolver.cell[field]=value
    assert score(truth,quoted(truth),resolver)['metrics']['correctness']['failed']==1

def test_displayed_literal_checked_for_quote_arm(truth):
    result=quoted(truth);result['answer']['claims'][0]['text']='Value -12.50.'
    assert score(truth,result,BoundResolver(truth))['metrics']['correctness']['failed']==1

def test_correct_number_cannot_launder_another_claim_citation(truth):
    result=outcome(truth);claim=result['answer']['claims'][0]
    claim['evidence_ids']=[]
    other=deepcopy(claim);other.update(id='other',text='Unrelated statement',value_refs=[],evidence_ids=[truth['required_evidence'][0]['evidence_id']])
    result['answer']['claims'].append(other)
    assert score(truth,result,BoundResolver(truth))['metrics']['citation_support']['failed']==1

def test_foreign_bound_provenance_fails_support(truth):
    resolver=BoundResolver(truth)
    resolver.ref=dict(resolver.ref,record_id='00000000-0000-4000-8000-000000000099')
    assert score(truth,outcome(truth),resolver)['metrics']['citation_support']['failed']==1
