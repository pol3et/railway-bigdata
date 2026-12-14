"""A selected chart supplies metadata; the model resolves language, never values."""
import asyncio
from copy import deepcopy
import json
import time

import pytest
from jsonschema import ValidationError

from railway_engine.runtime.loop.explanation import run
from railway_engine.skills.run import SkillRun
from .routing_support import fixture_selection
from .test_explain import MetadataPorts, saved, pin
from tests.engine.BE.live_fixture import query_args


class SelectedPorts(MetadataPorts):
    def __init__(self, damage=None):
        full = saved('AT', metric='rail.passenger_km', binding='eurostat.rail_pa_total.mio_pkm')
        full['spec']['view'] = dict(preset='line')
        rows = [dict(row_id=f'{geo}:{year}', values=dict(geo=geo, period=str(year), value='999999'))
                for geo in ('CZ', 'AT') for year in range(2016, 2019)]
        full['execution'] = dict(table=rows)
        full['presentation']['render_tables']['main'] = rows
        full['spec']['sources'][0]['query_ref']['arguments'].update(geo=['CZ','AT'],period_from='2016',period_to='2018')
        super().__init__([full])
        self.damage = damage
        self.messages = []

    async def complete(self, messages, tools, context, step, **kwargs):
        self.model_calls += 1
        self.messages.append(deepcopy(messages))
        assert kwargs['tool_choice'] == 'stats_query'
        assert [t['name'] for t in tools] == ['stats_query']
        assert '999999' not in json.dumps(messages) and 'UNTRUSTED' not in json.dumps(messages)
        args = query_args(['CZ']) | dict(binding_id='eurostat.rail_pa_total.mio_pkm',period_from='2016',period_to='2018')
        if self.damage == 'binding': args['binding_id'] = 'invented'
        if self.damage == 'rollup': args['rollup_to'] = 'A'
        if self.damage == 'countries': args['geo'] = ['CZ', 'AT']
        if self.damage == 'foreign_country': args['geo'] = ['HU']
        if self.damage == 'period': args['period_to'] = '2015'
        return dict(cost={'settled':None if self.damage=='unknown_usage' else 7},
                    tool_call=dict(name='stats_query',call_id='scope',arguments=args))


def exercise(question, damage=None):
    ports = SelectedPorts(damage)
    full = ports.widgets[0]
    # Focus is Austria; an explicit Czechia request overrides the selected cell.
    selected = pin(full, kind='point',row_ids=['AT:2018'],keys={'geo':'AT','period':'2018'})
    if damage == 'stale': selected['version'] = 2
    req = dict(selection=[selected],report_id='report',message={'text':question})
    skill = SkillRun(fixture_selection('explain-change'))
    async def execute():
        return [e async for e in run(ports,req,{'agent_run_id':'run'},asyncio.Event(),time.monotonic()+45,
            skill,lambda t,d,i:dict(type=t,data=d),time.monotonic())]
    return ports, asyncio.run(execute())


@pytest.mark.parametrize('question', [
    'Explain the change for Czechia from 2016 to 2018; distinguish measured change from causes.',
    'For Czechia, discuss the movement over the displayed interval and whether its drivers are evidenced.',
])
def test_selected_explanation_resolves_scope_from_metadata_without_a_question_parser(question):
    ports, events = exercise(question)
    assert ports.model_calls == 1
    assert ports.subject.geo == 'CZ' and ports.subject.metric_id == 'rail.passenger_km'
    assert (ports.subject.period_from,ports.subject.period_to) == ('2016','2018')
    assert ports.subject.series_ref['handle'] == 'h_saved'
    assert ports.tool_calls == 0
    assert not any(e['type']=='data-widget' for e in events)
    answer = next(e['data'] for e in events if e['type']=='data-answer')
    assert answer['widget_refs'] == [dict(widget_id=ports.widgets[0]['spec']['id'],version=1)]


@pytest.mark.parametrize('damage', ['binding','rollup','countries','period','foreign_country','unknown_usage','stale'])
def test_invalid_model_scope_never_freezes_or_queries_values(damage):
    from railway_engine.runtime.loop.ports import TurnFailure
    from railway_engine.statistics.types import ScopeError
    with pytest.raises((TurnFailure,ScopeError,ValueError,ValidationError)):
        exercise('Discuss Czechia over the displayed interval.',damage)
