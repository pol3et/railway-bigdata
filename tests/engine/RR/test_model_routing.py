"""A3: wording belongs to the model; the host only admits structure."""
import asyncio
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest
from jsonschema import Draft202012Validator, ValidationError

from railway_engine.skills.registry import load_registry
from railway_engine.runtime.loop.ports import TurnFailure


def routing():
    from railway_engine.runtime.routing import model
    return model


def registry():
    original = load_registry()
    skills = {}
    for ident, selection, evidence in (
        ('statistics', 'any', ['statistics']), ('refusal', 'any', []),
        ('capabilities', 'any', []), ('source-inspect', 'widget', []),
        ('widget-edit', 'widget', []), ('document-question', 'any', ['documents']),
    ):
        skill = original.skills[ident]
        manifest = deepcopy(skill.manifest)
        manifest.update(status='active', requires=dict(selection=selection, evidence=evidence, network='none', model=[]))
        skills[ident] = replace(skill, manifest=manifest)
    return replace(original, skills=skills)


def test_eligibility_uses_only_authorized_structure():
    api = routing()
    reg = registry()
    facts = api.RoutingFacts(evidence=frozenset({'statistics'}))
    assert {s.id for s in api.eligible_skills(reg, facts)} == {'statistics', 'refusal', 'capabilities'}
    facts = replace(facts, widgets=(dict(widget_id='w', version=1, render_hash='a'*64, kind='widget'),),
                    evidence=frozenset({'statistics', 'documents'}))
    assert {s.id for s in api.eligible_skills(reg, facts)} == set(reg.skills)
    assert 'widget-edit' not in {s.id for s in api.eligible_skills(reg, replace(facts, widgets=facts.widgets*2))}


def test_missing_capability_and_empty_registry_fail_closed():
    api = routing()
    reg = registry()
    m = deepcopy(reg.skills['statistics'].manifest)
    m['requires']['model'] = ['forced_plan']
    reg.skills['statistics'] = replace(reg.skills['statistics'], manifest=m)
    assert 'statistics' not in {s.id for s in api.eligible_skills(reg, api.RoutingFacts(evidence=frozenset({'statistics'})))}
    with pytest.raises(ValueError):
        api.eligible_skills(replace(reg, skills={}), api.RoutingFacts())


def test_selected_point_keeps_statistics_but_excludes_saved_widget_actions():
    api=routing()
    facts=api.RoutingFacts(widgets=({'kind':'point','widget_id':'w','version':1,'render_hash':'a'*64},),
                           evidence=frozenset({'statistics'}))
    assert {s.id for s in api.eligible_skills(registry(),facts)}=={'statistics','refusal','capabilities'}


def test_route_schema_is_fresh_closed_and_narrowed():
    api = routing()
    schema = api.route_schema(('statistics', 'refusal'))
    Draft202012Validator.check_schema(schema)
    assert set(schema['required']) == set(schema['properties']) == {'skill_id', 'second_choice', 'lookups'}
    assert schema['additionalProperties'] is False
    assert schema['properties']['skill_id']['enum'] == ['statistics', 'refusal']
    assert schema['properties']['second_choice']['enum'] == ['statistics', 'refusal', None]
    assert schema['properties']['lookups']['items']['additionalProperties'] is False
    schema['properties']['skill_id']['enum'].append('injected')
    assert api.route_schema(('refusal',))['properties']['skill_id']['enum'] == ['refusal']


@pytest.mark.parametrize('change', [
    {'skill_id':'foreign'}, {'second_choice':'foreign'}, {'lookups':[{'text':'x','kind':'document'}]},
    {'lookups':[{'text':'','kind':'geo'}]}, {'lookups':[{'text':'x'*241,'kind':'geo'}]},
    {'lookups':[{'text':str(i),'kind':'geo'} for i in range(9)]},
    {'lookups':[{'text':'HU','kind':'geo'}]*2}, {'extra':True},
])
def test_bad_decisions_do_not_become_fallbacks(change):
    api = routing()
    value = dict(skill_id='statistics', second_choice=None, lookups=[]) | change
    with pytest.raises((ValueError, ValidationError)):
        api.decode_route(value, ('statistics', 'refusal'))


@pytest.mark.parametrize('value', [
    {}, {'skill_id':'refusal','lookups':[]},
    '{"skill_id":"refusal","skill_id":"statistics","second_choice":null,"lookups":[]}',
    None, [],
])
def test_missing_or_duplicate_fields_are_invalid(value):
    with pytest.raises((ValueError, TypeError, ValidationError)):
        routing().decode_route(value, ('statistics','refusal'))


@pytest.mark.parametrize('encoded', [False, True])
def test_redundant_second_choice_is_normalized_without_mutating_provider_output(encoded):
    value = dict(skill_id='statistics', second_choice='statistics', lookups=[])
    before = deepcopy(value)
    changes = []
    actual = routing().decode_route(json.dumps(value) if encoded else value,
                                   ('statistics', 'refusal'), normalizations=changes,
                                   normalize_redundant_second_choice=True)
    assert actual == before | {'second_choice': None}
    assert value == before
    assert changes == [dict(field='second_choice', code='REDUNDANT_SECOND_CHOICE',
                            original='statistics', normalized=None)]


def test_router_projection_does_not_expose_source_text():
    api = routing()
    messages = api.router_messages('new question', task=dict(intent='statistics', title='POISON', history='POISON'),
        selection=[dict(widget_id='w', version=1, render_hash='a'*64, kind='widget', title='POISON', values='POISON')],
        skills=tuple(registry().skills.values()))
    assert 'POISON' not in json.dumps(messages)
    payload = json.loads(messages[-1]['content'])
    assert payload['task'] == {'intent':'statistics'}
    assert {card['id'] for card in payload['skills']} == set(registry().skills)
    assert all(set(card) == {'id','description','examples','not_for','requires'} for card in payload['skills'])


class RoutePorts:
    def __init__(self, value, *, name='route_decision', extra=None):
        self.value, self.name, self.extra = value, name, extra or {}
        self.records, self.lookups, self.calls = [], [], []
        self.gateway = SimpleNamespace(routing_qualified=True)

    def check(self, reserve=0): pass

    async def complete(self, messages, tools, ctx, step, **kwargs):
        self.calls.append((messages, tools, kwargs))
        return dict(tool_call=dict(name=self.name, arguments=self.value, call_id='route-1'),
                    cost=dict(settled=7), attempt_id='model-1') | self.extra

    async def record(self, ctx, seq, name, args):
        self.records.append((name,args))
        return ctx | {'tool_call_id':'route-record'}

    async def catalogue_lookup(self, ctx, name, args):
        self.lookups.append((name,args))
        return {'results':[{'candidates':[{'id':'HU','held':True}]}]}


@pytest.mark.parametrize('chosen', ['statistics','source-inspect','widget-edit'])
def test_selection_does_not_override_model_and_records_second_choice(chosen):
    api = routing()
    reg = registry()
    facts = api.RoutingFacts(widgets=({'widget_id':'w','version':1,'render_hash':'a'*64,'kind':'widget'},),
                             evidence=frozenset({'statistics'}))
    ports = RoutePorts(dict(skill_id=chosen,second_choice='refusal',lookups=[{'text':'Hungary','kind':'geo'}]))
    result = asyncio.run(api.select(dict(message=dict(text='arbitrary wording'),selection=list(facts.widgets),answer_to=None),
        ports=ports, context={}, registry=reg, facts=facts))
    assert result.selection.skill.id == chosen
    assert result.selection.entry()['shortlist'] == [chosen,'refusal']
    assert result.selection.entry()['selected_by'] == 'model'
    assert result.selection.entry()['classifier_used'] is True
    assert result.second_choice == 'refusal'
    assert ports.records[0][0] == 'route_decision'
    assert ports.lookups == [('catalogue_search', {'lookups':[{'text':'Hungary','kind':'geo'}]})]
    assert ports.calls[0][2] == {'phase':'route','tool_choice':'route_decision'}
    assert ports.calls[0][1][0]['strict'] is True


@pytest.mark.parametrize('name,extra', [('wrong_skill',{}),('route_decision',{'tool_call':None}),
    ('route_decision',{'tool_calls':[{}]}),('route_decision',{'cost':{'settled':None}})])
def test_no_wrong_empty_multiple_or_unsettled_call_is_recorded(name, extra):
    api = routing()
    ports = RoutePorts(dict(skill_id='refusal',second_choice=None,lookups=[]),name=name,extra=extra)
    with pytest.raises(TurnFailure):
        asyncio.run(api.select(dict(message=dict(text='question'),selection=[],answer_to=None), ports=ports,
            context={},registry=registry(),facts=api.RoutingFacts()))
    assert ports.records == [] and ports.lookups == []


def test_empty_lookup_batch_performs_no_lookup_io():
    api = routing()
    ports = RoutePorts(dict(skill_id='refusal',second_choice=None,lookups=[]))
    result = asyncio.run(api.select(dict(message=dict(text='question'),selection=[],answer_to=None),
        ports=ports, context={}, registry=registry(), facts=api.RoutingFacts()))
    assert result.lookups == [] and ports.lookups == []


@pytest.mark.parametrize('qualification',[False,None])
def test_unqualified_route_stops_before_model_accounting_or_dispatch(qualification):
    api=routing()
    ports=RoutePorts(dict(skill_id='capabilities',second_choice=None,lookups=[]))
    ports.gateway.routing_qualified=qualification
    with pytest.raises(TurnFailure) as caught:
        asyncio.run(api.select(dict(message=dict(text='question'),selection=[],answer_to=None),
            ports=ports,context={},registry=registry(),facts=api.RoutingFacts()))
    assert caught.value.code=='MODEL_UNQUALIFIED'
    assert ports.calls==[] and ports.records==[] and ports.lookups==[]


def test_citation_cell_does_not_authorize_saved_chart_edits():
    from railway_engine.runtime.routing.model import RoutingFacts, eligible_skills
    from railway_engine.skills.registry import load_registry
    facts=RoutingFacts(widgets=({'widget_id':'saved','version':1,'render_hash':'a'*64,'kind':'cell'},),
        evidence=frozenset({'statistics'}),model=frozenset({'named_tools','forced_plan'}))
    assert 'widget-edit' not in {s.id for s in eligible_skills(load_registry(),facts)}
    assert 'widget-undo' not in {s.id for s in eligible_skills(load_registry(),facts)}


def test_router_receives_frozen_statistics_scope_without_values_or_source_prose():
    from tests.engine.AP.fixtures import snapshot
    from railway_engine.runtime.routing.service import routing_catalogue
    data = snapshot()
    data['observations'][0]['value_num'] = '987654321'
    data['observations'][0]['source_body'] = 'UNTRUSTED_SOURCE_BODY'
    inventory = routing_catalogue(data)
    metric = next(m for m in inventory if m['metric_id'] == 'rail.passenger_km')
    annual = next(b for b in metric['bindings'] if b['frequency'] == 'A')
    assert {'CZ', 'PL', 'FR', 'DE'} <= set(annual['geos'])
    assert annual['period_from'] == '2010' and annual['period_to'] == '2025'
    messages = routing().router_messages('annual values in Czechia', task=None, selection=[],
        skills=tuple(registry().skills.values()), catalogue=inventory)
    assert json.loads(messages[-1]['content'])['catalogue'] == inventory
    assert '987654321' not in json.dumps(messages) and 'UNTRUSTED_SOURCE_BODY' not in json.dumps(messages)

    ports = RoutePorts(dict(skill_id='statistics', second_choice=None, lookups=[]))
    asyncio.run(routing()._select(dict(message={'text': 'annual values in Czechia'}),
        ports=ports, context={}, registry=registry(), facts=routing().RoutingFacts(evidence=frozenset({'statistics'})),
        catalogue=SimpleNamespace(catalogue=data)))
    assert json.loads(ports.calls[0][0][-1]['content'])['catalogue'] == inventory
