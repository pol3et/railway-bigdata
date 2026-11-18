"""Curated promises use typed proofs, never language matching or model calls."""
from copy import deepcopy
from dataclasses import replace
import asyncio

import pytest

from tests.engine.K.test_catalogue_service import catalogue
from railway_engine.skills.registry import default_registry
from railway_engine.runtime.routing.model import RoutingFacts, decode_route, eligible_skills, route_name, select
from tests.engine.RR.test_model_routing import RoutePorts


@pytest.fixture
def held(catalogue):
    snapshot = deepcopy(catalogue.snapshot)
    snapshot['series'] = []
    snapshot['observations'] = []
    for binding in snapshot['bindings']:
        binding['publisher_id'] = binding['binding_key'].split('.')[0]
        for geo in (['HU'] if binding['publisher_id'] == 'ksh' else ['AT', 'HU', 'DE', 'FR', 'PL']):
            sid = binding['binding_key'] + ':' + geo
            snapshot['series'].append(dict(id=sid, dataset_id=binding['dataset_id'], frequency=binding['frequency'],
                                          unit_code=binding['native_filter']['unit'],
                                          unit_multiplier='1000000' if binding['native_filter']['unit'].startswith('MIO') else '1000',
                                          dimensions=binding['native_filter'] | {'geo': geo}))
            axis = [str(y) for y in range(2008, 2026)] if binding['frequency'] == 'A' else [f'2025-Q{q}' for q in range(1, 5)]
            for period in axis:
                missing = geo == 'HU' and binding['binding_key'] == 'eurostat.rail_pa_total.ths_pas' and period == '2015'
                snapshot['observations'].append(dict(series_id=sid, period_key=period, has_value=not missing,
                    missing_reason='suppressed' if missing else None, flags=[], cell_flags=[]))
    snapshot['projects'] = [dict(target_key='project:koralm', project_id='fixture-koralm')]
    return snapshot


def inventory():
    return dict(document_count=1, project_ids=['fixture-koralm'])


def test_all_curated_examples_compile_and_accept_their_scripted_route(held):
    from railway_engine.api.stream.start_examples import load_config, checked_examples, compile_proofs
    registry = default_registry()
    config = load_config()
    result = checked_examples(held, registry, inventory(), config=config)
    assert len(config['items']) == len(result) == 8
    assert len({e['kind'] for e in result}) == 8
    facts = RoutingFacts(evidence=frozenset({'statistics', 'documents'}), model=frozenset({'named_tools', 'forced_plan'}))
    eligible = [s.id for s in eligible_skills(registry, facts)]
    for item in config['items']:
        # This is a scripted routing contract check, not a model accuracy claim.
        route = decode_route(dict(skill_id=item['skill'], second_choice=None, lookups=[]), eligible)
        assert route['skill_id'] == item['skill']
        assert route_name(item['skill']) == item['route']
        ports = RoutePorts(route)
        selected = asyncio.run(select(dict(message=dict(text=item['text']), selection=[], answer_to=None),
            ports=ports, context={}, registry=registry, facts=facts))
        assert selected.selection.skill.id == item['skill']
        assert selected.selection.route == item['route']
        assert ports.records[0] == ('route_decision', route)
        assert len(ports.calls) == 1  # Local scripted adapter; no gateway or provider.
        for plan in compile_proofs(item, held, registry):
            assert plan.coverage['observed'] > 0
            assert plan.skill_sha256 == registry.active['statistics'].digest
    assert all(set(item) == {'id', 'kind', 'text', 'shows', 'skill'} for item in result)


def test_absent_documents_and_projects_are_not_offered(held):
    from railway_engine.api.stream.start_examples import checked_examples
    result = checked_examples(held, default_registry(), dict(document_count=0, project_ids=[]))
    assert len(result) == 6
    assert not {'documents', 'project'} & {i['kind'] for i in result}
    assert next(i for i in result if i['kind'] == 'web')['skill'] == 'explain-change'
    assert 'consent' in next(i for i in result if i['kind'] == 'web')['shows'].lower()


def test_active_skill_is_required_including_statistical_dependency(held):
    from railway_engine.api.stream.start_examples import checked_examples
    registry = default_registry()
    registry = replace(registry, skills={k: v for k, v in registry.skills.items() if k != 'statistics'})
    assert {i['kind'] for i in checked_examples(held, registry, inventory())} == {'documents', 'project'}


def test_missing_cells_and_partial_cells_do_not_offer_complete_questions(held):
    from railway_engine.api.stream.start_examples import checked_examples
    for cell in held['observations']:
        if cell['period_key'] == '2014':
            cell['cell_flags'] = ['partial']
    result = checked_examples(held, default_registry(), inventory())
    assert 'compare' not in {i['kind'] for i in result}
    held['observations'] = []
    result = checked_examples(held, default_registry(), dict(document_count=0, project_ids=[]))
    assert result == []


def test_gaps_requires_both_native_eurostat_and_ksh_evidence(held):
    from railway_engine.api.stream.start_examples import checked_examples
    held['observations'] = [o for o in held['observations'] if not o['series_id'].startswith('ksh.')]
    result = checked_examples(held, default_registry(), inventory())
    assert 'gaps' not in {i['kind'] for i in result}


@pytest.mark.parametrize('mutation', ['duplicate', 'empty', 'unknown_skill', 'bad_ask', 'wrong_binding', 'too_few_geos'])
def test_invalid_config_or_unheld_scope_fails_closed(held, mutation):
    from railway_engine.api.stream.start_examples import load_config, checked_examples
    config = load_config()
    if mutation == 'duplicate':
        config['items'][1]['id'] = config['items'][0]['id']
    elif mutation == 'empty':
        config['items'] = []
    elif mutation == 'unknown_skill':
        config['items'][0]['skill'] = 'not-a-skill'
    elif mutation == 'bad_ask':
        config['items'][0]['proofs'][0]['ask']['steps'] = [{'op': 'invent'}]
    elif mutation == 'wrong_binding':
        config['items'][0]['proofs'][0]['binding'] = 'ksh.sza0016.mio_pkm'
    else:
        held['series'] = [s for s in held['series'] if s['dimensions']['geo'] in {'AT', 'HU'}]
    result = checked_examples(held, default_registry(), inventory(), config=config)
    if mutation in {'duplicate', 'empty'}:
        assert result == []
    elif mutation == 'too_few_geos':
        assert 'rank' not in {i['kind'] for i in result}
    else:
        assert config['items'][0]['id'] not in {i['id'] for i in result}


def test_unrelated_project_amounts_are_not_enough(held):
    from railway_engine.api.stream.start_examples import checked_examples
    result = checked_examples(held, default_registry(), dict(document_count=1, project_ids=['other-project']))
    assert 'project' not in {i['kind'] for i in result}
