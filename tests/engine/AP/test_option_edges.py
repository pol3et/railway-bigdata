from copy import deepcopy
from dataclasses import replace

import pytest

from railway_engine.ask.compile import CompileError, apply_patch
from railway_engine.rules.options import options_from_violation
from .fixtures import ask, snapshot, Q1
from .remaining_fixtures import normalized
from .safeguard_fixtures import compile_value, endpoint
from .test_safeguards import violations


def test_empty_reference_output_is_not_offered_as_a_checked_repair():
    value, question = normalized()
    value['references'] = [{'id':'EU27_2020','from':{'heard':'EU27_2020'}}]
    data = snapshot()
    for year in range(2010, 2016):
        endpoint(data,'EU27_2020',str(year),has_value=False,value_num=None,value_status=None,missing_reason='not_observed')
    found = violations(value,data,question=question+' EU27_2020')
    assert all(not v['fix_options'] for v in found)


def test_partial_reference_is_disclosed_in_coverage_certificate():
    value, question = normalized()
    value['references'] = [{'id':'EU27_2020','from':{'heard':'EU27_2020'}}]
    data = snapshot()
    endpoint(data,'EU27_2020','2013',has_value=False,value_num=None,value_status=None,missing_reason='suppressed')
    offered = [o for v in violations(value,data,question=question+' EU27_2020') for o in options_from_violation(v)]
    option = next(o for o in offered if o.generator=='absolute_values')
    assert any(m.geo=='EU27_2020' and m.reason=='suppressed' for m in option.coverage.missing)


@pytest.mark.parametrize('mode', ['zero','empty','partial','wrong_frequency','undeclared'])
def test_declared_denominator_needs_every_matching_nonzero_cell(monkeypatch, mode):
    import railway_engine.rules as rules
    registry = rules.load_registry()
    registry = replace(registry, denominators=() if mode=='undeclared' else (('per_capita','eurostat.rail_pa_total.ths_pas'),))
    monkeypatch.setattr(rules,'load_registry',lambda:registry)
    value, question = normalized()
    value['period']['to']='2014'; value['steps'][0]['to']='2014'
    value['normalization']['denominator']={'metric':'rail.passengers','from':{'heard':'passengers'}}
    data=snapshot()
    if mode=='zero': endpoint(data,'HU','2012',value_num='0')
    if mode=='empty': endpoint(data,'HU','2012',has_value=False,value_num=None,value_status=None)
    if mode=='partial': endpoint(data,'HU','2012',cell_flags=['partial'])
    if mode=='wrong_frequency':
        registry=replace(registry,denominators=(('per_capita','eurostat.rail_pa_quartal.ths_pas'),))
    assert any(v['rule']=='P-DEN-1' for v in violations(value,data,question=question))


def test_combining_patches_rejects_conflicts_and_preserves_all_omissions():
    from railway_engine.rules.options import _merge
    left={'period':{'to':'2014'},'not_applied':[{'text':'A','why':'unsupported_operation'}]}
    right={'period':{'to':'2015'},'not_applied':[{'text':'B','why':'unsupported_operation'}]}
    assert _merge(left,right) is None
    right['period']={'from':'2010'}
    merged=_merge(left,right)
    assert merged['period']=={'from':'2010','to':'2014'}
    assert [v['text'] for v in merged['not_applied']]==['A','B']
    assert left['period']=={'to':'2014'}
