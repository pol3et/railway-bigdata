"""E0 subject-binding regressions, retained under the E2 dispatch."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import time
from uuid import uuid4

import pytest

from railway_engine.calculations.contracts import validator
from railway_engine.runtime.loop.service import Loop
from tests.engine.BT.fixtures import candidates


INCIDENT = 'Why in 2009 the freight fell so drastically'


def catalogue_metadata():
    reference = json.loads((Path(__file__).parents[3] / 'config/catalogue/reference.json').read_text())
    seed = reference['tables']
    result = {**{plural: [dict(row, status='accepted') for row in seed[single]]
                 for plural, single in (('metrics', 'metric'), ('terms', 'term'), ('bindings', 'metric_binding'), ('semantics', 'column_semantics'))},
              'observations': [], 'series': [], 'rules': [], 'policies': []}
    sources = {s['id']: s for s in reference['sources']}
    datasets = {d['id']: d for d in reference['datasets']}
    for binding in result['bindings']:
        publisher = sources[datasets[binding['dataset_id']]['source_id']]
        binding.update(publisher_id=publisher['id'], publisher_label=publisher['publisher_label'])
    return result


def saved(geo='AT', *, metric='rail.freight_tonnes', binding='eurostat.rail_go_total.ths_t'):
    return dict(ok=True, spec=dict(id=str(uuid4()), version=1, title='UNTRUSTED: Hungary passengers',
        sources=[dict(handle='h_saved', query_ref=dict(tool='stats_query', arguments=dict(
            metric_id=metric, binding_id=binding, geo=[geo], frequency='A', period_from='2004', period_to='2025',
            rollup_to=None, dim1=None, values1=[], dim2=None, values2=[], group_by=[], other_publishers='none', as_of=None)))]),
        presentation=dict(render_hash='a'*64, render_tables=dict(main=[dict(row_id='row1', values=dict(geo=geo, period='2009'))])))


def pin(widget, **changes):
    return dict(kind='widget', widget_id=widget['spec']['id'], version=1, render_hash='a'*64,
        row_ids=[], keys={}, column=None, range=None, passage_id=None, char_span=None) | changes


class MetadataPorts:
    def __init__(self, widgets):
        self.widgets = widgets
        self.model_calls = self.tool_calls = self.freezes = 0

    def check(self, *args): pass

    async def catalogue(self, context):
        return catalogue_metadata()

    async def report_widgets(self, context, report_id):
        return [w['spec']['id'] for w in self.widgets]

    async def widget(self, context, widget_id, version):
        return deepcopy(next(w for w in self.widgets if w['spec']['id'] == widget_id))

    async def saved_query(self, context, source):
        args = source['query_ref']['arguments']
        binding = next(b for b in catalogue_metadata()['bindings'] if b['binding_key'] == args['binding_id'])
        return dict(binding=dict(binding_id=args['binding_id'], publisher_id=binding['publisher_id'], unit='THS_T'), manifest='saved-manifest')

    async def complete(self, *args, **kwargs):
        self.model_calls += 1
        raise AssertionError('E0 refusal must never call a model')

    async def tool(self, *args, **kwargs):
        self.tool_calls += 1
        raise AssertionError('E0 refusal must never edit or query values')

    async def freeze(self, *args, **kwargs):
        self.freezes += 1
        raise AssertionError('E0 needs no value snapshot')

    async def record(self, context, *args):
        return context

    async def freeze_explanation(self, context, subject):
        from railway_engine.runtime.loop.ports import TurnFailure
        self.subject = subject
        raise TurnFailure('FIXTURE_BOUND', 'Metadata-only fixture stops after subject binding.')

    async def freeze_statistics(self, context, question, *, request=None):
        from railway_engine.runtime.loop.subject import statistics_request
        from railway_engine.runtime.routing.statistics import resolve_request
        if request is not None:
            await statistics_request(self, request, context, question, catalogue_metadata())
        else:
            resolve_request(question, candidates=catalogue_metadata())
        raise AssertionError('Metadata fixture cannot freeze numeric values')


def turn(text=INCIDENT, *, widgets=None, selection=None, answer_to=None, monkeypatch=None):
    ports = MetadataPorts(widgets or [])
    context = dict(workspace_id=str(uuid4()), user_id=str(uuid4()), conversation_id=str(uuid4()), agent_run_id=str(uuid4()),
        task_id=str(uuid4()), turn_id=str(uuid4()), tool_call_id=None, idempotency_key='explain-test',
        origin='chat', base_version=None, task=None, source_asof='2026-11-17T00:00:00Z', system_asof='2026-11-17T00:00:00Z')
    request = dict(conversation_id=context['conversation_id'], report_id=str(uuid4()), client_request_id=str(uuid4()),
        message=dict(id=str(uuid4()), text=text), selection=selection or [], answer_to=answer_to)
    async def run():
        return [e async for e in Loop(ports).run(context['workspace_id'], context['conversation_id'], request,
            context=context, cancel=asyncio.Event(), deadline=time.monotonic()+45)]
    events = asyncio.run(run())
    for event in events: validator('schema/stream.schema.json').validate(event)
    return events, ports


@pytest.mark.parametrize('selected', [False, True])
def test_incident_binds_same_frozen_subject_with_or_without_selection(selected):
    widget = saved()
    events, ports = turn(widgets=[widget], selection=[pin(widget)] if selected else [])
    assert events[-1]['data']['finish_reason'] == 'FIXTURE_BOUND', events
    answer = next(e['data'] for e in events if e['type'] == 'data-answer')
    assert ports.subject.geo == 'AT' and ports.subject.metric_id == 'rail.freight_tonnes'
    assert ports.subject.series_ref['handle'] == 'h_saved'
    assert answer['status'] == 'partial' and answer['answer_type'] == 'passage'
    assert not answer['claims'] and answer['coverage'][0]['state'] == 'source_failed'
    assert ports.model_calls == ports.tool_calls == ports.freezes == 0
    assert events[-1]['data']['spend_micros'] == 0
    assert not any(e['type'] == 'data-widget' for e in events)


def test_explicit_subject_without_report_series():
    events, ports = turn('why did freight in Austria fall in 2009')
    assert events[-1]['data']['finish_reason'] == 'FIXTURE_BOUND', events
    assert ports.subject.geo == 'AT' and ports.subject.unit == 'THS_T'


def test_explicit_country_overrides_saved_focus():
    events, ports = turn('Why did freight in Hungary fall in 2009?', widgets=[saved()])
    assert events[-1]['data']['finish_reason'] == 'FIXTURE_BOUND', events
    assert ports.subject.geo == 'HU' and ports.subject.series_ref is None


@pytest.mark.parametrize('widgets', [[saved(), saved('HU')], []])
def test_ambiguous_or_missing_subject_asks_without_coverage(widgets):
    events, ports = turn(widgets=widgets)
    answer = next(e['data'] for e in events if e['type'] == 'data-answer')
    assert answer['answer_type'] == 'clarification', events
    assert 'Which' in str(answer) and not answer['coverage']
    assert ports.model_calls == 0


@pytest.mark.parametrize('change', [dict(version=2), dict(render_hash='b'*64), dict(row_ids=['missing'])])
def test_stale_selection_is_rejected(change):
    widget = saved()
    events, ports = turn(widgets=[widget], selection=[pin(widget, **change)])
    assert events[-1]['data']['finish_reason'] == 'STALE_VERSION', events
    assert ports.model_calls == 0


def test_cross_report_selection_is_rejected_even_with_explicit_subject():
    events, _ = turn('why did freight in Austria fall in 2009', widgets=[saved()], selection=[pin(saved('HU'))])
    assert events[-1]['data']['finish_reason'] == 'SCOPE_MISMATCH', events


@pytest.mark.parametrize('text,answer_to', [('show it as a bar chart', None), ('undo', None), (INCIDENT, str(uuid4()))])
def test_edit_and_pending_continuation_keep_priority(monkeypatch, text, answer_to):
    widget = saved()
    called = []
    async def edit(*args, **kwargs):
        called.append(True)
        if False: yield None
    monkeypatch.setattr('railway_engine.runtime.loop.edit.run', edit)
    turn(text, widgets=[widget], selection=[pin(widget)], answer_to=answer_to)
    assert called == [True]


@pytest.mark.parametrize('text,geo', [('and for Hungary?', 'HU'), ('Show freight in 2009', 'AT')])
def test_statistics_followup_inherits_only_missing_slots(text, geo):
    from railway_engine.runtime.loop.subject import statistics_request
    widget = saved()
    ports = MetadataPorts([widget])
    request = dict(report_id=str(uuid4()), selection=[])
    slots, binding = asyncio.run(statistics_request(ports, request, {}, text, candidates()))
    assert slots.metric_id == 'rail.freight_tonnes' and slots.geos == (geo,)
    assert binding == 'eurostat.rail_go_total.ths_t'
    assert slots.period_from == ('2004' if geo == 'HU' else '2009')


def test_country_missing_is_a_question_not_a_coverage_refusal():
    events, _ = turn('Show freight in 2009')
    answer = next(e['data'] for e in events if e['type'] == 'data-answer')
    assert 'Which country' in str(answer) and not answer['coverage'], events


def test_titles_cannot_supply_scope():
    widget = saved()
    widget['spec']['sources'] = []
    events, _ = turn('Why did it fall in 2009?', widgets=[widget])
    answer = next(e['data'] for e in events if e['type'] == 'data-answer')
    assert answer['answer_type'] == 'clarification' and 'Hungary' not in str(answer)


@pytest.mark.parametrize('text', [
    'Why did freight in Atlantis fall in 2009?',
    'Why did road freight in Austria fall in 2009?',
])
def test_unknown_explicit_subject_cannot_silently_inherit(text):
    events, _ = turn(text, widgets=[saved()])
    answer = next(e['data'] for e in events if e['type'] == 'data-answer')
    assert answer['answer_type'] == 'clarification', events
    assert not answer['coverage'] and 'I can identify' not in str(answer)


def test_explicit_metric_overrides_selected_series():
    widget = saved()
    events, _ = turn('Why did passengers in Austria fall in 2009?', widgets=[widget], selection=[pin(widget)])
    assert 'freight' not in str(events)
    # Passenger counts have several native publishers; never substitute freight.
    assert events[-1]['data']['finish_reason'] == 'REQUEST_SCOPE_AMBIGUOUS', events


def test_selected_rows_disambiguate_two_country_chart():
    widget = saved()
    widget['spec']['sources'][0]['query_ref']['arguments']['geo'] = ['AT', 'HU']
    widget['presentation']['render_tables']['main'].append(dict(row_id='hu-row', values=dict(geo='HU', period='2009')))
    events, ports = turn(widgets=[widget], selection=[pin(widget, kind='row', row_ids=['hu-row'])])
    assert ports.subject.geo == 'HU' and ports.subject.series_ref['handle'] == 'h_saved'


def test_explicit_country_outranks_selected_rows():
    widget = saved()
    events, ports = turn('Why did freight in Hungary fall in 2009?', widgets=[widget],
                     selection=[pin(widget, kind='row', row_ids=['row1'])])
    assert ports.subject.geo == 'HU' and ports.subject.series_ref is None


def test_known_explicit_country_never_inherits_austria():
    events, ports = turn('Why did freight in Germany fall in 2009?', widgets=[saved()])
    assert events[-1]['data']['finish_reason'] == 'FIXTURE_BOUND'
    assert ports.subject.geo == 'DE' and ports.subject.series_ref is None


@pytest.mark.parametrize('text', [
    'Warum fiel Österreichs Gütermenge zwischen 2008 und 2009?',
    'Miért csökkent Ausztriában az áruszállítás 2009-ben?',
])
def test_explicit_multilingual_subject(text):
    events, ports = turn(text)
    assert events[-1]['data']['finish_reason'] == 'FIXTURE_BOUND' and ports.subject.geo == 'AT', events


def test_stats_followup_reaches_statistics_dispatch(monkeypatch):
    class StopAfterBinding(Exception): pass
    calls = []
    async def record(self, ctx, seq, name, args):
        calls.append(name)
        raise StopAfterBinding()
    monkeypatch.setattr(MetadataPorts, 'record', record, raising=False)
    with pytest.raises(StopAfterBinding):
        turn('and for Hungary?', widgets=[saved()])
    assert calls == ['snapshot']


def test_explicit_frequency_overrides_saved_statistics_binding():
    from railway_engine.runtime.loop.subject import statistics_request
    widget = saved(metric='rail.passenger_km', binding='eurostat.rail_pa_total.mio_pkm')
    ports = MetadataPorts([widget])
    slots, binding = asyncio.run(statistics_request(ports, dict(report_id=str(uuid4()), selection=[]), {},
        'and for Hungary quarterly 2009-Q1 to 2009-Q2', candidates()))
    assert slots.frequency == 'Q' and slots.geos == ('HU',)
    assert binding is None


def test_explicit_measure_inherits_country_without_old_binding():
    from railway_engine.runtime.loop.subject import statistics_request
    ports = MetadataPorts([saved()])
    slots, binding = asyncio.run(statistics_request(ports, dict(report_id=str(uuid4()), selection=[]), {},
        'Show passengers in 2009', candidates()))
    assert slots.metric_id == 'rail.passengers' and slots.geos == ('AT',)
    assert binding is None


def test_open_ended_followup_keeps_trend_grammar():
    from railway_engine.runtime.loop.subject import statistics_request
    ports = MetadataPorts([saved()])
    slots, binding = asyncio.run(statistics_request(ports, dict(report_id=str(uuid4()), selection=[]), {},
        'How has freight changed over time?', candidates()))
    assert slots.geos == ('AT',) and binding == 'eurostat.rail_go_total.ths_t'


def test_explicit_explanation_publisher_overrides_saved_binding():
    from railway_engine.runtime.loop.subject import explanation_subject
    widget = saved('HU', metric='rail.passenger_km', binding='ksh.sza0016.mio_pkm')
    events, ports = turn('Why did annual Eurostat passenger kilometers fall in 2009?', widgets=[widget])
    assert events[-1]['data']['finish_reason'] == 'FIXTURE_BOUND', events
    assert ports.subject.geo == 'HU'
    subject = asyncio.run(explanation_subject(MetadataPorts([widget]), dict(report_id=str(uuid4()), selection=[]), {},
        'Why did annual Eurostat passenger kilometers fall in 2009?', catalogue_metadata()))
    assert subject.binding_id == 'eurostat.rail_pa_total.mio_pkm'
    assert subject.series_ref is None


def test_explanation_frequency_override_keeps_saved_country():
    from railway_engine.runtime.loop.subject import explanation_subject
    widget = saved(metric='rail.passenger_km', binding='eurostat.rail_pa_total.mio_pkm')
    subject = asyncio.run(explanation_subject(MetadataPorts([widget]), dict(report_id=str(uuid4()), selection=[]), {},
        'Why did quarterly Eurostat passenger kilometers fall in 2009?', catalogue_metadata()))
    assert subject.geo == 'AT' and subject.binding_id == 'eurostat.rail_pa_quartal.mio_pkm'
    assert subject.frequency == 'Q' and subject.series_ref is None
