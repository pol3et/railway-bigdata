"""Every plan rule is reached through Ask compilation and offers checked repairs."""
from copy import deepcopy
from dataclasses import replace

import pytest

from railway_engine.ask.catalogue import ReferenceData
from railway_engine.ask.compile import CompileError, apply_patch, compile_ask
from railway_engine.rules import Repair, load_registry
from .fixtures import Q1, Q2, TERRITORIES, ask, snapshot


def compile_value(value, question=Q1, **kwargs):
    return compile_ask(value, kwargs.pop('snapshot', snapshot()), question=question,
                       reference=kwargs.pop('reference', ReferenceData(territories=TERRITORIES)), **kwargs)


def violating_ask(rule):
    value, question = ask(), Q1
    if rule == 'P-ID-1':
        value['measures'][0]['metric'] = 'unknown'
    elif rule == 'P-ENT-1':
        value['geos'][0]['from'] = {'heard': 'invented'}
    elif rule == 'P-ENT-2':
        value['geos'][1]['from'] = {'heard': 'Australia'}
        question += ' Australia'
    elif rule == 'P-PER-1':
        value, question = ask(2), Q2 + ' 2009-2025'
        value['period'].update({'from':'2009', 'origin':{'heard':'2009-2025'}})
    elif rule == 'P-SIZE-1':
        value['steps'] = [{'op': 'rescale.index_base', 'base_period': '2010'}] * 7
    elif rule == 'P-GEO-2':
        value, question = ask(2), Q2 + ' EU27_2020'
        value['geo_set'] = None
        value['geos'] = [{'id': 'AT', 'from': {'heard': 'AT'}},
                         {'id': 'EU27_2020', 'from': {'heard': 'EU27_2020'}}]
    return value, question


@pytest.mark.parametrize('rule', ['P-ID-1', 'P-ENT-1', 'P-ENT-2', 'P-PER-1', 'P-MISS-1', 'P-SIZE-1', 'P-GEO-2'])
def test_each_rule_has_a_violating_ask_and_only_compilable_repairs(rule):
    value, question = violating_ask(rule)
    try:
        violations = compile_value(value, question).violations
    except CompileError as exc:
        violations = exc.violations
    matching = [v for v in violations if v['rule'] == rule]
    assert matching, rule
    options = [option for violation in matching for option in violation['fix_options']]
    assert options, rule
    for option in options:
        repaired = compile_value(apply_patch(value, option['patch']), question)
        assert repaired.coverage['observed'] > 0
        assert not any(v['severity'] == 'block' for v in repaired.violations)


@pytest.mark.parametrize('rule', ['P-ID-1', 'P-ENT-1', 'P-ENT-2', 'P-PER-1', 'P-MISS-1', 'P-SIZE-1', 'P-GEO-2'])
def test_each_rule_has_a_passing_ask(rule):
    value = ask()
    value['period']['to'] = '2014'
    value['steps'][0]['to'] = '2014'
    assert rule not in [v['rule'] for v in compile_value(value).violations]


def test_repairs_are_selected_from_the_rule_pack(monkeypatch):
    import railway_engine.rules as rules

    registry = load_registry()
    registry = replace(registry, rules=tuple(replace(r, repairs=()) if r.id == 'P-PER-1' else r for r in registry.rules))
    monkeypatch.setattr(rules, 'load_registry', lambda: registry)
    value, question = violating_ask('P-PER-1')
    with pytest.raises(CompileError) as exc:
        compile_value(value, question, auto_repair=True)
    assert next(v for v in exc.value.violations if v['rule'] == 'P-PER-1')['fix_options'] == []


def test_auto_repair_obeys_safe_flag_from_the_rule_pack(monkeypatch):
    import railway_engine.rules as rules

    registry = load_registry()
    registry = replace(registry, rules=tuple(replace(r, repairs=(Repair('clamp_period', False),))
                                            if r.id == 'P-PER-1' else r for r in registry.rules))
    monkeypatch.setattr(rules, 'load_registry', lambda: registry)
    value, question = violating_ask('P-PER-1')
    with pytest.raises(CompileError) as exc:
        compile_value(value, question, auto_repair=True)
    options = next(v for v in exc.value.violations if v['rule'] == 'P-PER-1')['fix_options']
    assert options and not any(option['safe'] for option in options)


def test_missing_territory_table_cannot_bypass_not_held_collision():
    value, question = violating_ask('P-ENT-2')
    with pytest.raises(CompileError, match='TERRITORY_REFERENCE_UNAVAILABLE'):
        compile_value(value, question, reference=ReferenceData(territories={'territories': []}))


def expanded_snapshot(extra_values=True):
    data = snapshot()
    metric = next(m for m in data['metrics'] if m['metric_key'] == 'rail.passenger_km')
    binding = next(b for b in data['bindings'] if b['metric_id'] == metric['id'] and b['frequency'] == 'A'
                   and b['binding_key'].startswith('eurostat.'))
    original = next(s for s in data['series'] if s['dataset_id'] == binding['dataset_id']
                    and s['dimensions']['geo'] == 'AT')
    original_observations = [o for o in data['observations'] if o['series_id'] == original['id']]
    for index in range(10):
        series = deepcopy(original)
        series.update(id='extra-' + str(index))
        series['dimensions']['geo'] = 'Z' + str(index)
        data['series'].append(series)
        for observation in original_observations:
            copied = deepcopy(observation)
            copied['series_id'] = series['id']
            if not extra_values:
                copied.update(has_value=False, value_num=None, missing_reason='not_observed')
            data['observations'].append(copied)
    return data


def test_expanded_set_is_size_checked_before_catalogue_geography_cap():
    data = expanded_snapshot()
    with pytest.raises(CompileError) as exc:
        compile_value(ask(2), Q2, snapshot=data)
    violation = next(v for v in exc.value.violations if v['rule'] == 'P-SIZE-1')
    assert violation['facts']['actual'] > 40
    assert violation['fix_options']


def test_non_reporting_set_members_do_not_exhaust_the_country_budget():
    pipeline = compile_value(ask(2), Q2, snapshot=expanded_snapshot(extra_values=False))
    assert len(pipeline.geos) == 32
    assert all('Z'+str(index) in pipeline.set_proof['excluded'] for index in range(10))


def test_geos_are_not_inferred_when_neither_geos_nor_set_is_requested():
    value = ask()
    value['geos'] = []
    with pytest.raises(CompileError, match='NO_COUNTRIES'):
        compile_value(value)


def test_period_anchor_cannot_silently_discard_one_explicit_bound():
    value = ask()
    value['period'] = {'from': '2011', 'anchor': 'latest', 'origin': {'heard': '2011'}}
    with pytest.raises(CompileError, match='ASK_SCHEMA'):
        compile_value(value, Q1 + ' 2011')


def test_invalid_period_types_have_compile_errors():
    value = ask()
    value['period']['from'] = 2010
    with pytest.raises(CompileError, match='ASK_SCHEMA'):
        compile_value(value)


def test_country_omission_repair_records_what_was_not_applied():
    value = ask()
    value['geos'].append({'id': 'AU', 'from': {'heard': 'Australia'}})
    with pytest.raises(CompileError) as exc:
        compile_value(value, Q1 + ' Australia')
    options = next(v for v in exc.value.violations if v['rule'] == 'P-ID-1')['fix_options']
    assert options
    for option in options:
        patched = apply_patch(value, option['patch'])
        assert any(entry['text'] in ('AU', 'Australia') and entry['why'] == 'territory_not_held'
                   for entry in patched['not_applied'])


def test_explicit_country_does_not_replace_the_requested_reporting_set():
    value = ask(2)
    value['geos'] = [{'id': 'AT', 'from': {'heard': 'AT'}}]
    pipeline = compile_value(value, Q2)
    assert len(pipeline.geos) == 32
    assert set(pipeline.set_proof['excluded']) == {'BE', 'ME', 'UK'}


def test_explicit_empty_country_is_kept_when_combined_with_reporting_set():
    value = ask(2)
    value['geos'] = [{'id': 'BE', 'from': {'heard': 'BE'}}]
    pipeline = compile_value(value, Q2 + ' BE')
    assert 'BE' in pipeline.geos
    assert len(pipeline.geos) == 33
    assert 'BE' not in pipeline.set_proof['excluded']
    assert any(cell['geo'] == 'BE' for cell in pipeline.coverage['missing'])


def test_unheld_named_set_member_is_a_catalogue_id_violation():
    value = ask(2)
    value['geo_set'] = {'id': 'fixture_set', 'from': {'heard': 'fixture set'}}
    reference = ReferenceData(territories=TERRITORIES, sets={'sets': [{'id': 'fixture_set', 'members': ['AT', 'XX']}]})
    with pytest.raises(CompileError) as exc:
        compile_value(value, Q2 + ' fixture set', reference=reference)
    assert any(v['rule'] == 'P-ID-1' and 'XX' in v['detail'] for v in exc.value.violations)


def test_malformed_territory_table_is_a_compile_error():
    value = ask()
    with pytest.raises(CompileError, match='TERRITORY_REFERENCE_INVALID'):
        compile_value(value, reference=ReferenceData(territories=[]))


def test_territory_collision_uses_held_catalogue_code_instead_of_iso_code():
    value = ask(2)
    value.update(geo_set=None, highlight=[], geos=[{'id': 'EL', 'from': {'heard': 'Greece'}}])
    reference = ReferenceData(territories={'territories': [
        {'code': 'GR', 'catalogue_code': 'EL', 'held': True, 'names': {'en': ['Greece']}}]})
    pipeline = compile_value(value, Q2 + ' Greece', reference=reference)
    assert not any(v['rule'] == 'P-ENT-2' for v in pipeline.violations)


@pytest.mark.parametrize(('geo', 'code', 'heard'), [('HU', 'HU', 'Венгрия'), ('UK', 'GB', 'Британия')])
def test_exact_territory_names_and_aliases_do_not_get_correction_notices(geo, code, heard):
    value = ask()
    value['geos'] = [{'id': geo, 'from': {'heard': heard}}]
    reference = ReferenceData(territories={'territories': [
        {'code': code, 'catalogue_code': geo, 'held': True,
         'names': {'en': 'Hungary' if geo == 'HU' else 'United Kingdom', 'ru': 'Венгрия' if geo == 'HU' else 'Великобритания'},
         'aliases': {'ru': [] if geo == 'HU' else ['Британия']}}]})
    pipeline = compile_value(value, Q1 + ' ' + heard, reference=reference)
    assert not any(c['id'] == geo for c in pipeline.corrections)


def test_compiled_reading_states_operation_parameters_and_highlight():
    value = ask(2)
    value['steps'].append({'op': 'top_n', 'n': 5})
    value['outputs'] = [{'show': 'step', 'step': 2}]
    pipeline = compile_value(value, Q2)
    assert 'select 2025' in pipeline.understood_as
    assert 'rank descending' in pipeline.understood_as
    assert 'top 5' in pipeline.understood_as
    assert 'highlight Austria' in pipeline.understood_as
    assert 'percent change from 2010 to 2015' in compile_value(ask()).understood_as


def two_measures():
    value = ask()
    value['measures'].append({'metric': 'rail.passenger_km', 'from': {'heard': 'passenger kilometres'}})
    return value, Q1 + ' passenger kilometres'


def test_two_measures_are_preserved_as_separate_native_series():
    value, question = two_measures()
    value.update(steps=[], outputs=[{'show': 'series'}])
    assert len(compile_value(value, question).sources) == 2


def test_arithmetic_cannot_silently_ignore_the_second_measure():
    value, question = two_measures()
    with pytest.raises(CompileError, match='MULTI_MEASURE_REQUIRES_APPEND'):
        compile_value(value, question)


def test_explicit_append_rejects_different_metric_definitions():
    value, question = two_measures()
    value['steps'].insert(0, {'op': 'append', 'source': 1})
    with pytest.raises(CompileError, match='P-CMP-1') as exc:
        compile_value(value, question)
    assert any(v['rule'] == 'P-CMP-1' and v['path'] == '/steps/0' for v in exc.value.violations)


def test_explicit_append_rejects_duplicate_observation_scopes():
    value = ask()
    value['measures'].append(deepcopy(value['measures'][0]))
    value['steps'].insert(0, {'op': 'append', 'source': 1})
    with pytest.raises(CompileError, match='APPEND_OVERLAP'):
        compile_value(value)


def test_reference_must_exist_in_every_selected_binding():
    value, question = two_measures()
    value.update(steps=[], outputs=[{'show': 'series'}], references=[{'id': 'EU27_2020', 'from': {'heard': 'EU27_2020'}}])
    data = snapshot()
    metric = next(m for m in data['metrics'] if m['metric_key'] == 'rail.passengers')
    datasets = {b['dataset_id'] for b in data['bindings'] if b['metric_id'] == metric['id']}
    data['series'] = [s for s in data['series'] if not (s['dataset_id'] in datasets and s['dimensions']['geo'] == 'EU27_2020')]
    with pytest.raises(CompileError, match='REFERENCE_BINDING_UNAVAILABLE'):
        compile_value(value, question + ' EU27_2020', snapshot=data)


def test_known_unheld_named_set_members_are_stated_as_exclusions():
    value = ask(2)
    value['geo_set'] = {'id': 'fixture_set', 'from': {'heard': 'fixture set'}}
    territories = deepcopy(TERRITORIES)
    territories['territories'].append({'code': 'CY', 'catalogue_code': None, 'held': False, 'names': {'en': 'Cyprus'}})
    reference = ReferenceData(territories=territories, sets={'sets': [{'id': 'fixture_set', 'members': ['AT', 'CY']}]})
    pipeline = compile_value(value, Q2 + ' fixture set', reference=reference)
    assert pipeline.geos == ('AT',)
    assert pipeline.set_proof['excluded'] == ['CY']
    assert any('excluded: CY' in entry['text'] for entry in pipeline.assumptions)


def test_default_frequency_is_stated_by_the_compiler():
    pipeline = compile_value(ask())
    assert any(entry['code'] == 'FREQUENCY_ANNUAL' and 'annual' in entry['text'] for entry in pipeline.assumptions)
