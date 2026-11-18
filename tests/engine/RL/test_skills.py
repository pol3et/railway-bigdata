"""E1 regression: changing route precedence or model input bytes must fail."""
import asyncio
import importlib.util
import json

import pytest

from .skill_replay import BASELINE, CASES, replay


@pytest.mark.parametrize('name',['capability','capability_selected','sources','undo','pending_answer',
    'pending_beats_help','pending_beats_undo','document_question','project','project_narrow'])
def test_existing_executor_payloads_preserved_after_explicit_route(name):
    result=asyncio.run(replay(name))
    assert result.pop('route_calls')==int(not name.startswith('pending'))
    # Only the recorded route prefix and its authorized selection read are new.
    if 'route_decision' in result['calls']:
        result['calls'].remove('route_decision')
        if CASES[name][1]:result['calls'].remove('widget')
    expected=json.loads(BASELINE.read_text())[name]
    if name=='document_question':
        # The versioned document skill now searches before selecting a report.
        # Its bad-tool safety and executor trace remain pinned independently.
        assert result.pop('prefixes') != expected.pop('prefixes')
    assert result==expected


def test_registry_explanation_is_available_without_a_text_selector():
    from railway_engine.skills.registry import default_registry
    from railway_engine.skills import selection
    assert 'explain-change' in default_registry().active
    assert not hasattr(selection,'select') and not hasattr(selection,'RULES')


@pytest.mark.parametrize('name',['statistics','lookup','unsupported','sources_missing_selection','edit_missing_selection'])
def test_changed_routes_force_model_interpretation(name):
    result=asyncio.run(replay(name))
    assert result['route_calls']==1 and result['prefixes']
    assert result['calls'][0]=='route_decision'
    assert result['events'][-1]['data']['finish_reason']=='INVALID_MODEL_OUTPUT'
