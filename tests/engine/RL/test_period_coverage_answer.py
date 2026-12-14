from copy import deepcopy

from railway_engine.ask.compile import CompileError
import pytest


def test_unheld_period_uses_compiler_facts_without_substituting_a_value():
    from railway_engine.runtime.loop.period_coverage import coverage_answer
    violation=dict(rule='P-PER-1',severity='block',facts=dict(requested=['1990'],held=['2004','2005','2018'],missing=['1990']))
    error=CompileError('P-PER-1',[violation])
    ask=dict(measures=[{'metric':'rail.passenger_km'}],geos=[{'id':'AT'}])
    answer=coverage_answer(error,ask)
    assert answer['answer_type']=='coverage' and not answer['claims']
    assert all(s in ' '.join(answer['limitations']) for s in ('1990','2004','2018','Austria','not held'))
    assert answer['coverage'][0]['state']=='not_covered'
    # Partial overlap and unrelated guard failures still require checked repair.
    partial=deepcopy(violation);partial['facts']['requested'].append('2004')
    assert coverage_answer(CompileError('P-PER-1',[partial]),ask) is None
    assert coverage_answer(CompileError('P-GEO-1',[dict(violation,rule='P-GEO-1')]),ask) is None


def test_real_compiler_keeps_the_period_guard_and_supplies_the_coverage_proof():
    from tests.engine.AP.fixtures import ask,snapshot
    from railway_engine.ask.compile import compile_ask
    from railway_engine.runtime.loop.period_coverage import coverage_answer
    value=ask()
    for entity in [*value['measures'],*value['geos']]:entity['from']={'context':'fixture'}
    value.update(period={'from':'1990','to':'1990','origin':{'heard':'1990'}},
        steps=[{'op':'select_point','period':'1990'}],outputs=[{'show':'step','step':0}])
    with pytest.raises(CompileError) as caught:
        compile_ask(value,snapshot(),question='1990',trusted_context={'fixture':['rail.passengers','HU','AT']})
    assert caught.value.code=='P-PER-1'
    result=coverage_answer(caught.value,value)
    assert result['claims']==[] and '2010 to 2025' in result['limitations'][0]
