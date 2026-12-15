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
    context = json.loads(ports.calls[0][0][1]['content'])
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


def test_unpublished_approved_chart_proves_current_years_for_a_new_statistics_answer(monkeypatch):
    from .test_agentic_planning import submit
    selected = dict(widget_id='w', version=3, render_hash='a'*64, kind='cell',
                    chart=chart(preset='table', start='2016', end='2018'))
    base = dict(selected_charts=[selected])
    run, ports, _, _ = fixture(monkeypatch, [submit()], selected=True, base=base,
                               question='And Austria for those same years?')
    result = asyncio.run(run())
    assert result.frozen is not None
    assert ports.calls[0][0][-1] == dict(role='user', content='And Austria for those same years?')
    proof = ports.compile_contexts[0]['trusted_context']['selection.1']
    assert {'CZ','2016','2018','2016/2018','rail.passenger_km','A'} <= set(proof)
    context = json.loads(ports.calls[0][0][1]['content'])
    assert context['selected_ask'] is None
    assert context['selected_charts'][0]['origin_key']=='selection.1'


def test_planner_does_not_offer_a_patch_without_an_authorized_saved_ask(monkeypatch):
    from railway_engine.runtime.loop import planning
    from .test_agentic_planning import submit
    from jsonschema import Draft202012Validator
    real_tools = planning.plan_tools
    run, ports, _, _ = fixture(monkeypatch, [submit()])
    monkeypatch.setattr(planning, 'plan_tools', real_tools)
    asyncio.run(run())
    schema = next(t['parameters'] for t in ports.calls[0][1] if t['name']=='submit_plan')
    from railway_engine.ask.wire import encode_patch
    foreign = dict(ask=None, patch=encode_patch({'period':dict(
        **{'from':'2016','to':'2016'}, origin={'heard':'2016'})}),
                   base_ref=dict(ask_id='00000000-0000-4000-8000-000000000001',version=1))
    assert not Draft202012Validator(schema).is_valid(foreign)


def test_current_chart_proves_only_its_bound_publisher(monkeypatch):
    from .test_agentic_planning import submit
    selected = dict(widget_id='w',version=3,render_hash='a'*64,kind='cell',chart=chart())
    run, ports, _, _ = fixture(monkeypatch, [submit()], base=dict(selected_charts=[selected]))
    original = ports.planning_context
    async def catalogue(ctx):
        result = await original(ctx)
        result.catalogue['bindings'] = [
            dict(binding_key='eurostat.rail_pa_total.mio_pkm',publisher_id='bound-publisher'),
            dict(binding_key='other-binding',publisher_id='foreign-publisher')]
        return result
    monkeypatch.setattr(ports,'planning_context',catalogue)
    asyncio.run(run())
    proof = ports.compile_contexts[0]['trusted_context']['selection.1']
    assert 'bound-publisher' in proof
    assert 'foreign-publisher' not in proof
