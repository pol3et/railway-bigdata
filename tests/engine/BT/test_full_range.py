"""Open-ended native requests retain the full geography-specific published range."""
from copy import deepcopy
import pytest
from tests.engine.K.test_catalogue_service import catalogue
from railway_engine.runtime.routing.statistics import resolve_request, ScopeError
from railway_engine.runtime.loop.statistics_scope import bind_scope, admit_call, limitations


@pytest.mark.parametrize('question', [
    'Freight in Austria over years',
    'How has rail freight in Hungary changed over time?',
    'Rail passengers in Austria history',
    'Rail passenger traffic in Hungary trend',
])
def test_no_date_language_uses_published_default(question, catalogue):
    slots = resolve_request(question, candidates=catalogue.snapshot)
    assert slots.period_from is None and slots.period_to is None


@pytest.mark.parametrize('frequency', ['A', 'Q'])
def test_default_range_uses_requested_country_and_frequency(frequency, catalogue):
    snapshot = deepcopy(catalogue.snapshot)
    binding = next(b for b in snapshot['bindings'] if b['binding_key'] == ('eurostat.rail_pa_total.mio_pkm' if frequency == 'A' else 'eurostat.rail_pa_quartal.mio_pkm'))
    all_series = [s for s in snapshot['series'] if s['dataset_id'] == binding['dataset_id'] and s['dimensions']['unit'] == 'MIO_PKM']
    requested = next(s for s in all_series if s['dimensions']['geo'] == 'AT')
    other = next(s for s in all_series if s['dimensions']['geo'] == 'HU')
    row = next(o for o in snapshot['observations'] if o['series_id'] == other['id'])
    earlier, later = ('1990', '2025') if frequency == 'A' else ('1990-Q1', '2025-Q4')
    snapshot['observations'].extend([row | {'period_key': earlier}, row | {'period_key': later}])
    question = f'Rail passenger kilometres in Austria {"annual" if frequency == "A" else "quarterly"} over years'
    scope = bind_scope(resolve_request(question, candidates=snapshot), manifest={'catalogue': snapshot}, manifest_handle='test')
    expected = sorted(o['period_key'] for o in snapshot['observations'] if o['series_id'] == requested['id'])
    assert (scope.period_from, scope.period_to) == (expected[0], expected[-1])
    assert any(f'covering {expected[0]}–{expected[-1]}, the full published range' in text for text in limitations(scope))


def test_shorter_scope_remains_rejected(catalogue):
    scope = bind_scope(resolve_request('Freight in Austria over years', candidates=catalogue.snapshot),
        manifest={'catalogue': catalogue.snapshot}, manifest_handle='test')
    args = dict(metric_id=scope.metric_id, binding_id=scope.binding_id, geo=list(scope.geos), frequency=scope.frequency,
                period_from=scope.period_from, period_to=scope.period_to, rollup_to=None, dim1=None, dim2=None,
                values1=[], values2=[], group_by=[], other_publishers='none', as_of=None)
    admit_call(scope, 'stats_query', args, source_handle=None)
    with pytest.raises(ScopeError) as exc:
        admit_call(scope, 'stats_query', args | {'period_from': scope.period_to}, source_handle=None)
    assert exc.value.code == 'REQUEST_SCOPE_MISMATCH'


def test_full_published_range_keeps_missing_endpoints_and_interior_gaps(catalogue):
    snapshot = deepcopy(catalogue.snapshot)
    sid = 'eurostat.rail_go_total.ths_t:AT'
    endpoint = next(o for o in snapshot['observations'] if o['series_id'] == sid)
    snapshot['observations'].extend([
        endpoint | dict(period_key='2008', has_value=False, missing_reason='suppressed'),
        endpoint | dict(period_key='2013', has_value=False, missing_reason='not_observed'),
    ])
    scope = bind_scope(resolve_request('Freight in Austria over years', candidates=snapshot),
        manifest={'catalogue': snapshot}, manifest_handle='test')
    assert (scope.period_from, scope.period_to) == ('2008', '2013')
    notes = ' '.join(limitations(scope))
    assert 'covering 2008–2013, the full published range for Austria' in notes


def test_open_ended_query_schema_pins_full_range_before_any_model_choice(catalogue):
    from railway_engine.runtime.loop.service import planning_definitions
    from jsonschema import validate, ValidationError
    scope = bind_scope(resolve_request('Freight in Austria over years', candidates=catalogue.snapshot),
        manifest={'catalogue': catalogue.snapshot}, manifest_handle='test')
    tools = planning_definitions(scope, None, None, [])
    assert [t['name'] for t in tools] == ['stats_query']
    args = dict(metric_id=scope.metric_id, binding_id=scope.binding_id, geo=list(scope.geos), frequency=scope.frequency,
                period_from=scope.period_from, period_to=scope.period_to, rollup_to=None, dim1=None, dim2=None,
                values1=[], values2=[], group_by=[], other_publishers='none', as_of=None)
    validate(args, tools[0]['parameters'])
    with pytest.raises(ValidationError):
        validate(args | {'period_from': scope.period_to}, tools[0]['parameters'])


@pytest.mark.parametrize('question,metric,first,last,status', [
    ('Freight in Austria over years', 'rail.freight_tonnes', '2010', '2023', 'completed'),
    ('Rail passenger kilometres in Hungary over years', 'rail.passenger_km', '2004', '2025', 'partial'),
])
def test_full_range_turn_retains_every_period_and_reports_gaps(db, ctx, question, metric, first, last, status):
    import asyncio
    import json
    from tests.engine.BT.test_turn import turn
    geo = 'AT' if 'Austria' in question else 'HU'

    class PublishedRange:
        def complete(self, role, messages, *args, **kwargs):
            history = [json.loads(m['content']) for m in messages if m['role'] == 'tool']
            if not history:
                name = 'stats_query'
                arguments = dict(metric_id=metric, binding_id=None, geo=[geo], frequency='A', period_from=first,
                    period_to=last, rollup_to=None, dim1=None, dim2=None, values1=[], values2=[],
                    group_by=[], other_publishers='none', as_of=None)
            elif len(history) == 1:
                name = 'analyze'
                arguments = dict(handle=history[0]['result']['handle'], recipe='difference', from_period=first,
                    to_period=last, left_row_id=None, right_row_id=None, base_period=None, per=['geo'])
            elif len(history) == 2:
                name = 'render_widget'
                arguments = dict(handle=history[0]['result']['handle'], preset='line', title=None)
            else:
                name = 'final_answer'
                widget = history[2]['result']['data']
                arguments = dict(status='completed', reason=None, answer_type='comparison',
                    claims=history[1]['metadata']['railway/claims'], verdicts=[], coverage=[],
                    widget_refs=[dict(widget_id=widget['widget_id'], version=widget['version'])],
                    limitations=[], question=None, next_actions=[])
            return dict(tool_call=dict(name=name, arguments=arguments, call_id='full-'+str(len(history))), cost={'settled': 0})

    events, _ = asyncio.run(turn(db, ctx, question, PublishedRange()))
    assert events[-1]['data']['status'] == status, events[-1]
    answer = next(e['data'] for e in events if e['type'] == 'data-answer')
    assert f'covering {first}–{last}, the full published range for' in ' '.join(answer['limitations'])
    widget = next(e['data'] for e in events if e['type'] == 'data-widget')
    rows = next(iter(widget['render_tables'].values()))
    assert len(rows) == int(last) - int(first) + 1
    if status == 'partial':
        assert len(answer['claims']) == 1  # Valid endpoints; the interior gap remains explicit.
        assert any('2015–2023' in c['detail'] and 'suppressed' in c['detail'] for c in answer['coverage'])
    calls = db.execute('SELECT args FROM conv.tool_call WHERE agent_run_id=%s AND tool_name=%s',
                       (ctx['agent_run_id'], 'stats_query')).fetchall()
    assert calls[0][0]['period_from'] == first and calls[0][0]['period_to'] == last


def test_explicit_period_does_not_require_observed_history(catalogue):
    snapshot = deepcopy(catalogue.snapshot)
    at_series = {s['id'] for s in snapshot['series'] if s['dimensions']['geo'] == 'AT'}
    snapshot['observations'] = [o for o in snapshot['observations'] if o['series_id'] not in at_series]
    slots = resolve_request('Rail passenger kilometres in Austria in 2010', candidates=snapshot)
    scope = bind_scope(slots, manifest={'catalogue': snapshot}, manifest_handle='test')
    assert (scope.period_from, scope.period_to) == ('2010', '2010')
    assert not scope.full_published_range


@pytest.mark.parametrize('frequency,binding_key,first,last', [
    ('A', 'eurostat.rail_pa_total.mio_pkm', '2010', '2011'),
    ('Q', 'eurostat.rail_pa_quartal.mio_pkm', '2010-Q1', '2011-Q1'),
])
def test_full_range_uses_publisher_rows_not_synthetic_padding(frequency, binding_key, first, last, catalogue):
    snapshot = deepcopy(catalogue.snapshot)
    sid = binding_key+':AT'
    source = next(o for o in snapshot['observations'] if o['series_id'] == sid)
    padding = ['1990', '2025'] if frequency == 'A' else ['1990-Q1', '2025-Q4']
    captures = []
    for i, period in enumerate(padding):
        record = 'synthetic-padding-'+str(i)
        snapshot['observations'].append(source | dict(record_id=record, period_key=period, has_value=False, missing_reason='not_observed'))
        captures.append(dict(record_id=record, selector={'selector_type': 'csv_cell', 'row_ordinal': 0}))
    question = f'Rail passenger kilometres in Austria {"annual" if frequency == "A" else "quarterly"} over years'
    scope = bind_scope(resolve_request(question, candidates=snapshot),
        manifest={'catalogue': snapshot, 'captures': captures}, manifest_handle='test')
    assert (scope.period_from, scope.period_to) == (first, last)
