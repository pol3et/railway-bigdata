"""M17: synthetic development truth shaped like widget-hu-1..6 returns.

The real returns supply the label shape, not test identities or observed values.
Chart data below is synthetic; no sealed-final cases or hosted calls are used.
"""
from copy import deepcopy
import json

import pytest

from railway_engine.evaluation.checkpoint.scorer import score_case
from test_effects import normal, snapshot


CHART_CASES = [
    ('1', ('2010', '2011'), ()),
    ('2', ('2010', '2011', '2012'), ()),
    ('3', ('2011', '2012', '2013'), ()),
    ('4', ('2012', '2013', '2014'), ()),
    ('5', ('2013', '2014', '2015'), ('2015',)),
    ('6', ('2014', '2015', '2016'), ('2015', '2016')),
]


class ChartResolver:
    def __init__(self, periods, gaps):
        self.evidence_rows = [dict(
            obligation='chart-data', record_id=f'00000000-0000-4000-8000-{p.zfill(12)}',
            passage_id=None, evidence_id=f'00000000-0000-4000-9000-{p.zfill(12)}',
            locator=json.dumps(dict(column='OBS_VALUE', key=dict(TIME_PERIOD=p, geo='HU', unit='MIO_PKM'))),
        ) for p in periods]
        self.data = dict(
            columns=[dict(name='series', data_type='string'), dict(name='geo', data_type='string'),
                     dict(name='period', data_type='string'),
                     dict(name='value', data_type='decimal', unit_code='MIO_PKM')],
            data=[], lineage=[],
        )
        for index, (period, evidence) in enumerate(zip(periods, self.evidence_rows)):
            value = None if period in gaps else str(20 + index)
            self.data['data'].append(dict(
                row_id=period, values=dict(series='synthetic-hu', geo='HU', period=period, value=value),
                cells={'value': dict(value=value, value_status='suppressed' if value is None else 'observed', cell_flags=[])},
                evidence_ids=[evidence['evidence_id']],
            ))
            self.data['lineage'].append(dict(
                output_row_key=period, input_record_id=evidence['record_id'], role='value', step_id=None, decision_id=None,
            ))

    def result(self, handle):
        return deepcopy(self.data)

    def evidence(self, ident):
        return next(e for e in self.evidence_rows if e['evidence_id'] == ident)


@pytest.fixture
def chart_case(truth, request):
    suffix, periods, gaps = getattr(request, 'param', CHART_CASES[-1])
    resolver = ChartResolver(periods, gaps)
    rubric = f'Create one new chart from the selected rows: synthetic-hu for {", ".join(periods)} in million passenger-km'
    if gaps:
        rubric += f'; {", ".join(gaps)} stay as gaps (no value in the source), not filled or estimated'
    truth.update(
        case_id=f'synthetic-widget-hu-{suffix}', category='widget_operation', intent='widget_edit',
        answer_type='widget_change', targets=[], semantic_rubric=rubric + '.',
        required_evidence=deepcopy(resolver.evidence_rows),
        expected_effects=dict(allow_extra=False, changes=[dict(
            widget_alias='widget-1', operation='create', path='/symbolic-v1', before=None, after=None,
        )]),
    )
    chart = snapshot()
    chart['spec']['sources'][0]['query_ref']['arguments'].update(geo=['HU'], period_from=periods[0], period_to=periods[-1])
    result = dict(outcome='completed', route='widget_edit', reused=False, effects=normal([], [chart], resolver), answer=dict(
        status='completed', reason=None, answer_type='widget_change',
        claims=[dict(id='chart', text='Chart from the selected source rows.', relation='observed',
                     evidence_ids=[e['evidence_id'] for e in resolver.evidence_rows],
                     value_refs=[], quote_refs=[], corroborated_by=[], independence=None)],
        verdicts=[], coverage=[], widget_refs=[dict(widget_id=chart['widget_id'], version=1)],
        limitations=[], question=None, next_actions=[],
    ))
    return truth, result, resolver


def score_chart(chart_case, semantic=True):
    truth, result, resolver = chart_case
    judgments = dict(support=True)
    if semantic is not None:
        judgments['semantic'] = semantic
    return score_case(truth, result, resolver=resolver, judgments=judgments)


@pytest.mark.parametrize('chart_case', CHART_CASES, indirect=True, ids=[f'widget-hu-{c[0]}-shape' for c in CHART_CASES])
def test_null_after_matches_normalized_chart_edit(chart_case):
    scored = score_chart(chart_case)
    assert scored['metrics']['effects']['passed'] == 1
    assert scored['metrics']['citation_completeness']['passed'] == len(chart_case[0]['required_evidence'])
    assert scored['completion']['answerable_tasks_completed'] == 1


@pytest.mark.parametrize('semantic,metric,complete', [(True, 'passed', True), (False, 'failed', True), (None, 'pending', False)])
def test_chart_content_requires_semantic_judgment(chart_case, semantic, metric, complete):
    scored = score_chart(chart_case, semantic)
    assert scored['metrics']['effects']['passed'] == 1
    assert scored['metrics']['correctness'][metric] == 1
    assert scored['complete'] is complete
    assert scored['completion']['answerable_tasks_completed'] == int(semantic is True)


@pytest.mark.parametrize('content', ['rows', 'unit', 'gaps'])
def test_wrong_chart_content_fails_semantic_rubric(chart_case, content):
    effect = chart_case[1]['effects'][0]
    after = json.loads(effect['after'])
    if content == 'rows':
        after['result']['rows'].pop()
    elif content == 'unit':
        after['result']['columns'][-1]['unit_code'] = 'EUR'
    else:
        after['result']['rows'][-1]['values']['value'] = '999'
        after['result']['rows'][-1]['cells']['value'].update(value='999', value_status='observed')
    effect['after'] = json.dumps(after)
    # Content is judged against the rubric by the human, never inferred from prose.
    scored = score_chart(chart_case, semantic=False)
    assert scored['metrics']['effects']['passed'] == 1
    assert scored['metrics']['correctness']['failed'] == 1
    assert scored['completion']['answerable_tasks_completed'] == 0


@pytest.mark.parametrize('field,value', [('widget_alias', 'widget-2'), ('operation', 'append'), ('path', '/')])
def test_wrong_effect_identity_fails_even_with_semantic_approval(chart_case, field, value):
    chart_case[1]['effects'][0][field] = value
    scored = score_chart(chart_case)
    assert scored['metrics']['effects']['failed'] == 1
    assert scored['completion']['answerable_tasks_completed'] == 0


@pytest.mark.parametrize('operation', ['rescale', 'append', 'annotate', 'undo'])
def test_null_after_does_not_require_an_exact_before_state(chart_case, operation):
    chart_case[0]['expected_effects']['changes'][0]['operation'] = operation
    chart_case[1]['effects'][0].update(operation=operation, before='{"previous":"chart state"}')
    assert score_chart(chart_case)['metrics']['effects']['passed'] == 1


@pytest.mark.parametrize('mutation', ['missing', 'extra', 'duplicate'])
def test_allow_extra_false_preserves_change_count(chart_case, mutation):
    effects = chart_case[1]['effects']
    if mutation == 'missing':
        effects.clear()
    else:
        extra = deepcopy(effects[0])
        if mutation == 'extra':
            extra.update(widget_alias='widget-2', operation='annotate')
        effects.append(extra)
    scored = score_chart(chart_case)
    assert scored['metrics']['effects']['failed'] == 1
    assert scored['completion']['answerable_tasks_completed'] == 0


@pytest.mark.parametrize('changed', [False, True])
def test_makes_no_chart_change_rejects_any_effect(chart_case, changed):
    truth, result, _ = chart_case
    truth.update(semantic_rubric='Makes no chart change.', required_evidence=[])
    truth['expected_effects']['changes'] = []
    if not changed:
        result['effects'] = []
    scored = score_chart(chart_case)
    assert scored['metrics']['effects']['failed' if changed else 'passed'] == 1
    assert scored['completion']['answerable_tasks_completed'] == int(not changed)


@pytest.mark.parametrize('mutation', [None, 'before', 'after', 'order'])
@pytest.mark.parametrize('after', ['annotated', ''])
def test_mixed_null_and_exact_changes_preserve_states_and_order(chart_case, mutation, after):
    truth, result, _ = chart_case
    truth['expected_effects']['changes'].append(dict(
        widget_alias='widget-1', operation='annotate', path='/symbolic-v1', before='original', after=after,
    ))
    result['effects'].append(dict(
        widget_alias='widget-1', operation='annotate', path='/symbolic-v1', before='original', after=after,
    ))
    if mutation == 'order':
        result['effects'].reverse()
    elif mutation:
        result['effects'][1][mutation] = 'different'
    scored = score_chart(chart_case)
    assert scored['metrics']['effects']['passed' if mutation is None else 'failed'] == 1
    assert scored['completion']['answerable_tasks_completed'] == int(mutation is None)


@pytest.mark.parametrize('usable', [True, False])
def test_unknown_effects_stay_pending_only_for_usable_outcome(chart_case, usable):
    chart_case[1]['effects'] = None
    if not usable:
        chart_case[1]['outcome'] = 'failed'
    scored = score_chart(chart_case)
    assert scored['metrics']['effects']['pending' if usable else 'failed'] == 1
    assert scored['completion']['answerable_tasks_completed'] == 0
