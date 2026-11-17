from copy import deepcopy

import pytest

from railway_engine.ask.compile import CompileError, apply_patch
from .fixtures import Q2, ask, snapshot
from .safeguard_fixtures import compile_value, endpoint


def total_ask():
    value=ask(2)
    value['steps']=[{'op':'select_point','period':'2025'}, {'op':'aggregate','fn':'sum','across':'geo'}]
    return value


def total_violation(value, data):
    with pytest.raises(CompileError) as exc:
        compile_value(value,data,question=Q2)
    return next(v for v in exc.value.violations if v['rule']=='P-GEO-1')


def test_forbidden_total_offers_published_aggregate_and_ranked_members():
    value,data=total_ask(),snapshot()
    violation=total_violation(value,data)
    assert violation['path']=='/steps/1'
    options=violation['fix_options']
    assert {o['generator'] for o in options}=={'use_published_aggregate','rank_members'}
    assert all(not o['safe'] for o in options)
    for option in options:
        patched=apply_patch(value,option['patch'])
        plan=compile_value(patched,data,question=Q2)
        assert plan.coverage['observed']>0
        assert plan.not_applied
        assert not any(s['op']=='aggregate' for s in plan.steps)
        if option['generator']=='use_published_aggregate':
            assert plan.geos==('EU27_2020',) and plan.highlight==()
            assert 'published' in option['label'].lower()
            assert any(a['code']=='PUBLISHED_AGGREGATE' for a in plan.assumptions)
        else:
            assert len(plan.geos)==32 and 'EU27_2020' not in plan.geos
            assert plan.steps[-1]['op']=='rank'


@pytest.mark.parametrize('change',['missing','null','wrong_publisher','wrong_class'])
def test_aggregate_option_requires_same_publisher_class_and_usable_cell(change):
    value,data=total_ask(),snapshot()
    if change=='missing': endpoint(data,'EU27_2020','2025',has_value=False,value_num=None)
    elif change=='null': endpoint(data,'EU27_2020','2025',value_num=None)
    else:
        # Move the aggregate series to a different binding, leaving the chosen
        # country's publisher/class with no aggregate coverage.
        for binding in list(data['bindings']):
            if not binding['binding_key'].startswith('eurostat.') or binding['frequency']!='A': continue
            foreign=deepcopy(binding)
            foreign.update(id=binding['id']+'-other',binding_key=binding['binding_key']+'.other',
                           dataset_id=binding['dataset_id']+'-other')
            foreign['publisher_id' if change=='wrong_publisher' else 'comparability_class']='other'
            data['bindings'].append(foreign)
            for series in data['series']:
                if series['dataset_id']==binding['dataset_id'] and series['dimensions']['geo']=='EU27_2020':
                    series['dataset_id']=foreign['dataset_id']
    violation=total_violation(value,data)
    assert violation['fix_options']
    assert all(o['generator']=='rank_members' for o in violation['fix_options'])


def test_published_aggregate_provenance_is_not_a_blanket_default_exemption():
    value=ask(2); value['geo_set']=None; value['highlight']=[]
    value['geos']=[{'id':'EU27_2020','from':{'default':'repair.P-GEO-1'}}]
    value['steps']=[{'op':'select_point','period':'2025'}]; value['outputs']=[{'show':'step','step':0}]
    assert compile_value(value,question=Q2).geos==('EU27_2020',)
    data=snapshot(); endpoint(data,'EU27_2020','2025',has_value=False,value_num=None)
    with pytest.raises(CompileError) as exc: compile_value(value,data,question=Q2)
    assert any(v['rule']=='P-ENT-1' for v in exc.value.violations)
    value['geos'][0]['from']={'default':'repair.anything'}
    with pytest.raises(CompileError) as exc: compile_value(value,question=Q2)
    assert any(v['rule']=='P-ENT-1' for v in exc.value.violations)


def test_latest_anchor_can_offer_both_published_and_ranked_alternatives():
    value,data=total_ask(),snapshot()
    value['period']={'anchor':'latest','origin':{'default':'period.latest'}}
    options=total_violation(value,data)['fix_options']
    assert {o['generator'] for o in options}=={'use_published_aggregate','rank_members'}
    for option in options:
        plan=compile_value(apply_patch(value,option['patch']),data,question=Q2)
        assert plan.period_from==plan.period_to=='2025'
