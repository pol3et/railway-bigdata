"""E1 regression: changing route precedence or model input bytes must fail."""
import asyncio
import importlib.util
import json

import pytest

from .skill_replay import BASELINE, CASES, replay


@pytest.mark.parametrize('name', [name for name in CASES if not name.startswith('explanation') and name not in {'statistics','lookup','unsupported','edit'}])
def test_existing_route_events_and_call_prefix_are_identical(name):
    assert asyncio.run(replay(name)) == json.loads(BASELINE.read_text())[name]


def test_registry_exists_and_e2_is_selectable():
    assert importlib.util.find_spec('railway_engine.skills'), 'Skill registry is missing'
    from railway_engine.skills.registry import load_registry
    from railway_engine.skills.selection import select
    registry = load_registry()
    assert registry.skills['explain-change'].manifest['status'] == 'active'
    assert 'explain-change' in registry.active
    choice = select(dict(message=dict(text='Why did freight in Austria fall in 2009?'), selection=[], answer_to=None), registry=registry)
    assert choice.skill.id == 'explain-change' and choice.route == 'explanation'


@pytest.mark.parametrize('name',['statistics','lookup','unsupported'])
def test_changed_routes_force_model_interpretation(name):
    result=asyncio.run(replay(name))
    assert result['calls']==['complete']
    assert result['events'][-1]['data']['finish_reason']=='INVALID_MODEL_OUTPUT'
    assert result['prefixes']
