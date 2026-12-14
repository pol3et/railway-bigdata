"""Current chart metadata, never cells or prose, informs semantic planning."""
import asyncio
from copy import deepcopy
import json

import pytest

from railway_engine.runtime.routing.service import router_messages
from .test_agentic_planning import ASK, call, fixture


def chart(preset='bar', countries=('CZ',), start='2016', end='2020'):
    return dict(preset=preset, countries=list(countries), period_from=start, period_to=end,
                sources=[dict(metric_id='rail.passenger_km', binding_id='eurostat.rail_pa_total.mio_pkm', frequency='A')])


@pytest.mark.parametrize('question,current', [
    ('Add Germany for those same years.', chart()),
    ('Show only 2017 and 2018.', chart(countries=('CZ','DE'))),
])
def test_current_chart_reaches_router_and_statistics_switch(monkeypatch, question, current):
    selected = dict(widget_id='w', version=2, render_hash='a'*64, kind='point', chart=current,
                    title='SOURCE_INJECTION', values=['999999'])
    payload = json.loads(router_messages(question, task=None, selection=[selected])[-1]['content'])
    assert payload['selection'][0]['chart'] == current
    assert 'SOURCE_INJECTION' not in json.dumps(payload) and '999999' not in json.dumps(payload)
    base = dict(stored_ask_ref=dict(ask_id='saved',version=1), ask=deepcopy(ASK),
                compile_context=dict(question='original prose',trusted_context={}), selected_charts=[selected])
    run, ports, _, _ = fixture(monkeypatch, [call('wrong_skill', {'skill_id':'widget-edit'})],
                               selected=True, base=base, question=question)
    outcome = asyncio.run(run())
    assert outcome.switch == 'widget-edit' and not ports.compiles
    context = json.loads(ports.calls[0][0][2]['content'])
    assert context['selected_charts'][0]['chart'] == current


def test_chart_projection_uses_effective_rows_and_excludes_values_and_prose():
    from railway_engine.runtime.routing.service import selected_chart
    full = dict(spec=dict(view=dict(preset='bar', ir={'title':'SOURCE_INJECTION'}),
        sources=[dict(query_ref=dict(metric_id='rail.passenger_km',binding_id='native',frequency='A',
                                    title='SOURCE_INJECTION',geo=['OLD'],period_from='1900',period_to='2099'))]),
        execution=dict(table=[dict(values=dict(geo=geo,period=period,value='999999',title='SOURCE_INJECTION'))
                              for geo in ('CZ','DE') for period in ('2017','2018')]))
    before = deepcopy(full)
    actual = selected_chart(full)
    assert actual == dict(preset='bar', countries=['CZ','DE'],period_from='2017',period_to='2018',
                         sources=[dict(metric_id='rail.passenger_km',binding_id='native',frequency='A')])
    assert full == before
    assert 'SOURCE_INJECTION' not in json.dumps(actual) and '999999' not in json.dumps(actual)
    assert selected_chart(dict(spec={'view':{'preset':'source_comparison'}})) is None
