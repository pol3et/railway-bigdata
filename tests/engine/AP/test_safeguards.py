from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace

import pytest

from railway_engine.ask.compile import CompileError, apply_patch
from .fixtures import ask, snapshot
from .safeguard_fixtures import compile_value, endpoint, semantics, two_sources


def violations(value, data=None, **kwargs):
    try:
        return compile_value(value, data, **kwargs).violations
    except CompileError as exc:
        return exc.violations


def matching(value, rule, data=None, **kwargs):
    found = [v for v in violations(value, data, **kwargs) if v['rule'] == rule]
    assert found, rule
    return found


def test_demo_and_pct_rank_top_n_remain_composable():
    value = ask()
    value['steps'] += [{'op':'rank','order':'desc'}, {'op':'top_n','n':1}]
    value['outputs'] = [{'show':'step','step':2}]
    plan = compile_value(value)
    assert plan.step_types == ('cross_section', 'table', 'table')
    assert plan.coverage['observed'] == 11
    assert not any(v['severity']=='block' for v in plan.violations)


@pytest.mark.parametrize('field,value,rule', [
    ('unit_dimension', None, 'P-UNIT-1'), ('scale_to_base', None, 'P-UNIT-1'),
    ('scale_to_base', '0', 'P-UNIT-1'), ('geo_rollup', None, 'P-CMP-1')])
def test_missing_or_invalid_semantics_fail_closed(field, value, rule):
    data = snapshot()
    for sem in semantics(data): sem[field] = value
    assert matching(ask(), rule, data)[0]['severity'] == 'block'


def test_mixed_dimensions_and_definitions_have_typed_diagnostics_and_native_repair():
    value = two_sources()
    found = violations(value)
    assert {'P-UNIT-1', 'P-CMP-1'} <= {v['rule'] for v in found}
    for v in found:
        if v['rule'] not in ('P-UNIT-1', 'P-CMP-1'): continue
        assert v['path'] == '/steps/0'
        assert v['fix_options']
        for option in v['fix_options']:
            plan = compile_value(apply_patch(value, option['patch']))
            assert len(plan.sources) == 2 and not plan.steps
            assert plan.not_applied
            assert all(s['publisher_id'] in plan.understood_as and s['comparability_class'] in plan.understood_as
                       for s in plan.sources)


def test_indexed_operand_is_not_treated_as_native_when_appended():
    value = two_sources()
    value['steps'].insert(0, {'op':'rescale.index_base','base_period':'2010'})
    assert matching(value, 'P-UNIT-1')[0]['path'] == '/steps/1'


@pytest.mark.parametrize('step', [
    {'op':'select_point','period':'2015-Q1'},
    {'op':'rescale.index_base','base_period':'2010-Q1'},
    {'op':'change.pct','from':'2010-Q1','to':'2015-Q1','by':'geo'}])
def test_frequency_mismatch_is_structured_and_annual_repair_is_checked(step):
    value = ask(); value['steps'] = [step]; value['outputs'] = [{'show':'step','step':0}]
    result = matching(value, 'P-FREQ-1')
    options = [o for v in result for o in v['fix_options']]
    assert options
    assert all(compile_value(apply_patch(value, o['patch'])).frequency == 'A' for o in options)


@pytest.mark.parametrize('mode', ['missing', 'null', 'zero', 'suppressed', 'partial'])
def test_index_base_cannot_execute_missing_zero_or_unsupported_partial(mode):
    data, value = snapshot(), ask()
    value['steps'] = [{'op':'rescale.index_base','base_period':'2010'}]
    changes = {'missing': dict(has_value=False, value_num=None), 'null': dict(value_num=None),
               'zero': dict(value_num='0'), 'suppressed': dict(has_value=False, value_num=None, missing_reason='suppressed'),
               'partial': dict(cell_flags=['partial'])}[mode]
    endpoint(data, 'HU', '2010', **changes)
    v = matching(value, 'P-PER-2', data)[0]
    assert v['severity'] == 'block' and v['facts']['geo'] == 'HU'
    assert v['fix_options']


@pytest.mark.parametrize('op', ['change.pct','change.diff','summary'])
def test_missing_change_endpoints_warn_instead_of_refusing_partial_answer(op):
    value = ask(); value['steps'][0]['op'] = op
    if op == 'summary': value['steps'][0].pop('by')
    plan = compile_value(value)
    vs = [v for v in plan.violations if v['rule']=='P-PER-2']
    assert vs and all(v['severity']=='warn' for v in vs)
    assert any(v['facts']['period']=='2015' for v in vs)


def test_explicit_skill_policy_revokes_operations_and_pins_identity():
    from railway_engine.rules.types import SkillPolicy
    policy = SkillPolicy('statistics','1.0',('select_point',),('plan',),'1'*64)
    value = ask(); value['steps'] = [{'op':'select_point','period':'2014'}]
    p = compile_value(value, skill=policy)
    assert p.skill_sha256 == policy.sha256
    assert p.sha256 != compile_value(value, skill=replace(policy, sha256='2'*64)).sha256
    value['steps'].append({'op':'rank','order':'desc'})
    v = matching(value,'P-OP-1',skill=policy)[0]
    assert v['path']=='/steps/1/op' and 'select_point' in v['message']
    assert v['fix_options']
    for o in v['fix_options']: compile_value(apply_patch(value,o['patch']),skill=policy)


def test_skill_cannot_enable_unimplemented_operation_or_skip_plan_rules():
    from railway_engine.rules.types import SkillPolicy
    for policy in (SkillPolicy('other','1',('rank',),('plan',),'a'*64),
                   SkillPolicy('statistics','1',('rank',),(), 'a'*64),
                   SkillPolicy('statistics','1',('median',),('plan',),'a'*64)):
        with pytest.raises(CompileError, match='SKILL_POLICY'):
            compile_value(skill=policy)


def test_unknown_operation_has_allowed_names_and_checked_native_patch():
    value = ask(); value['steps'] = [{'op':'invented'}]
    v = matching(value,'P-OP-1')[0]
    assert v['path']=='/steps/0/op' and 'change.pct' in v['message']
    assert v['fix_options']
    for o in v['fix_options']: assert not compile_value(apply_patch(value,o['patch'])).steps


def test_unknown_operation_does_not_hide_other_schema_errors():
    value = ask(); value['steps']=[{'op':'invented'}]; value['missing']='fill_zero'
    with pytest.raises(CompileError,match='ASK_SCHEMA'): compile_value(value)


def test_duplicate_observation_and_geography_keys_are_rejected():
    data=snapshot(); data['observations'].append(deepcopy(data['observations'][0]))
    with pytest.raises(CompileError,match='DUPLICATE_OBSERVATIONS'): compile_value(data=data)
    value=ask(); value['geos'].append(deepcopy(value['geos'][0]))
    with pytest.raises(CompileError,match='DUPLICATE_COUNTRIES'): compile_value(value)


def test_parallel_compiles_are_identical_and_do_not_mutate_inputs():
    data,value=snapshot(),ask(); before=deepcopy((data,value))
    with ThreadPoolExecutor(max_workers=3) as pool:
        hashes=list(pool.map(lambda _:compile_value(value,data).sha256,range(6)))
    assert len(set(hashes))==1 and (data,value)==before


def test_empty_catalogue_has_no_fabricated_repair():
    data=snapshot()
    for key in ('series','observations','bindings'): data[key]=[]
    assert all(not v['fix_options'] for v in violations(ask(),data))


def test_rank_on_partial_native_group_is_blocked_before_execution():
    value,data=ask(),snapshot()
    value['steps']=[{'op':'select_point','period':'2014'},{'op':'rank','order':'desc'}]
    value['outputs']=[{'show':'step','step':1}]
    endpoint(data,'HU','2014',cell_flags=['partial'])
    assert matching(value,'P-PER-2',data)[0]['severity']=='block'


def test_change_then_rank_preserves_empty_partial_result_instead_of_blocking_other_country():
    value,data=ask(),snapshot()
    value['steps'] += [{'op':'rank','order':'desc'}]
    value['outputs']=[{'show':'step','step':1}]
    endpoint(data,'HU','2010',cell_flags=['partial'])
    assert not any(v['severity']=='block' for v in compile_value(value,data).violations)


@pytest.mark.parametrize('bad_steps',[None,42,'rank'])
def test_malformed_steps_raise_schema_diagnostics_not_python_errors(bad_steps):
    value=ask(); value['steps']=bad_steps
    with pytest.raises(CompileError,match='ASK_SCHEMA'): compile_value(value)


def test_unheld_quarterly_frequency_offers_real_annual_binding():
    value=ask()
    value['frequency']={'value':'Q','origin':{'heard':'quarterly'}}
    value['period'].update({'from':'2010-Q1','to':'2015-Q4'})
    value['steps'][0].update({'from':'2010-Q1','to':'2015-Q4'})
    question='passengers in hungurary in 2010-2015 vs austria quarterly'
    found=matching(value,'P-FREQ-1',question=question)
    options=[o for v in found for o in v['fix_options']]
    assert options
    for option in options:
        plan=compile_value(apply_patch(value,option['patch']),question=question)
        assert plan.frequency=='A' and plan.coverage['observed']==11
        assert plan.not_applied
