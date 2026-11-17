from copy import deepcopy
from dataclasses import replace

import pytest

from railway_engine.ask.compile import CompileError, apply_patch
from railway_engine.calculations.contracts import validator
from .fixtures import Q1, ask, snapshot
from .remaining_fixtures import combined, future, normalized, quarterly
from .safeguard_fixtures import compile_value, endpoint
from .test_safeguards import matching, violations


@pytest.mark.parametrize('kind', ['per_capita', 'per_km'])
def test_normalization_schema_and_explicit_null_patch(kind):
    value, _ = normalized(kind)
    validator('schema/ask.schema.json').validate(value)
    validator('schema/ask.schema.json#/$defs/Patch').validate({'normalization': None})
    assert apply_patch(value, {'normalization': None})['normalization'] is None


@pytest.mark.parametrize('kind', ['per_capita', 'per_km'])
def test_missing_denominator_offers_absolute_values_and_ranking(kind):
    value, question = normalized(kind)
    violation = matching(value, 'P-DEN-1', question=question)[0]
    assert violation['path'] == '/normalization'
    assert violation['severity'] == 'block'
    assert {o['generator'] for o in violation['fix_options']} == {'absolute_values', 'rank_absolute'}
    for option in violation['fix_options']:
        assert not option['safe']
        repaired = compile_value(apply_patch(value, option['patch']), question=question)
        assert repaired.ask['normalization'] is None and repaired.not_applied
        assert any(kind in omission['text'] for omission in repaired.not_applied)


def test_normalization_origin_must_be_proved_and_id_cannot_declare_eligibility():
    value, question = normalized()
    value['normalization']['origin'] = {'heard': 'invented'}
    assert matching(value, 'P-ENT-1', question=question)[0]['path'] == '/normalization'
    value['normalization']['origin'] = {'heard': 'per_capita'}
    value['normalization']['denominator'] = {'metric': 'rail.passengers', 'from': {'heard': 'passengers'}}
    assert matching(value, 'P-DEN-1', question=question)


@pytest.mark.parametrize('step,cohort', [(False, False), (True, False), (False, True)])
def test_future_values_are_blocked_before_dispatch_and_never_auto_clamped(step, cohort):
    value, question = future(step=step, cohort=cohort)
    found = violations(value, question=question, auto_repair=True)
    v = next(v for v in found if v['rule'] == 'P-FCST-1')
    assert v['path'] == ('/steps/0/period' if step else '/period/to')
    assert not any(v['rule'] == 'P-PER-1' for v in found)
    assert v['fix_options'] and all(not o['safe'] for o in v['fix_options'])
    assert {o['generator'] for o in v['fix_options']} == {'published_series'}
    for option in v['fix_options']:
        repaired = compile_value(apply_patch(value, option['patch']), question=question)
        assert repaired.period_to <= '2025' and repaired.coverage['observed']
        assert repaired.not_applied and not repaired.steps


def test_horizon_ignores_null_future_rows_and_other_country_values():
    data, value = snapshot(), ask()
    value['period']['to'] = '2027'
    value.update(steps=[], outputs=[{'show': 'series'}])
    for geo, has_value in [('HU', False), ('AT', False), ('DE', True)]:
        for series in data['series']:
            if series['dimensions']['geo'] != geo:
                continue
            original = next(o for o in data['observations'] if o['series_id'] == series['id'])
            row = deepcopy(original)
            row.update(period_key='2027', has_value=has_value, value_num='1' if has_value else None,
                       value_status='observed' if has_value else None, missing_reason=None if has_value else 'not_observed')
            data['observations'].append(row)
    v = matching(value, 'P-FCST-1', data)[0]
    assert v['facts']['last_published'] == '2025'


def test_quarterly_future_guard_and_published_repair():
    value, data, question = quarterly()
    v = matching(value, 'P-FCST-1', data, question=question)[0]
    assert v['facts']['last_published'] == '2010-Q4'
    assert v['fix_options']
    for o in v['fix_options']:
        assert compile_value(apply_patch(value, o['patch']), data, question=question).period_to == '2010-Q4'


def test_past_missing_endpoint_remains_partial_and_unmodified():
    plan = compile_value()
    assert 'P-FCST-1' not in {v['rule'] for v in plan.violations}
    assert plan.coverage['observed'] == 11
    assert any(v['rule'] == 'P-PER-2' for v in plan.violations)


def test_no_empty_repair_or_inference_from_incomplete_coverage():
    data = snapshot()
    data['observations'] = []
    value, question = future()
    with pytest.raises(CompileError):
        compile_value(value, data, question=question)
    data = snapshot()
    data['coverage_complete'] = False
    with pytest.raises(CompileError, match='COVERAGE_INCOMPLETE'):
        compile_value(value, data, question=question)


def test_multiple_blockers_have_one_fully_checked_disclosed_alternative():
    value, question = combined()
    found = violations(value, question=question)
    assert {'P-DEN-1', 'P-FCST-1', 'P-GEO-1'} <= {v['rule'] for v in found}
    options = [o for v in found for o in v['fix_options']]
    assert options
    for option in options:
        plan = compile_value(apply_patch(value, option['patch']), question=question)
        assert plan.ask['normalization'] is None
        assert len(plan.not_applied) >= 3
        assert not option['safe']


def test_omission_overflow_is_not_truncated():
    value, question = normalized()
    value['not_applied'] = [{'text': f'qualifier {i}', 'why': 'unsupported_operation'} for i in range(8)]
    assert all(not v['fix_options'] for v in violations(value, question=question))


def test_median_and_trend_stay_hidden_until_implemented_and_allowed():
    from .test_forbidden_totals import total_ask
    from .fixtures import Q2
    for value, question in [future(), (total_ask(), Q2)]:
        options = [o for v in violations(value, question=question) for o in v['fix_options']]
        assert options
        assert all(o['generator'] not in ('median_across', 'fit_trend') for o in options)


def test_denominator_predicate_accepts_only_compatible_typed_facts():
    import railway_engine.rules.types as types
    from railway_engine.rules import evaluate
    assert hasattr(types, 'DenominatorNeed')
    need = types.DenominatorNeed('/normalization', 'per_capita', 'population', True, ())
    assert not any(v.rule == 'P-DEN-1' for v in evaluate(types.RuleContext(denominator_needs=(need,))))
    assert any(v.rule == 'P-DEN-1' for v in evaluate(types.RuleContext(denominator_needs=(replace(need, compatible=False),))))
