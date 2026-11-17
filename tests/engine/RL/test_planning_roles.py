import asyncio
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
import threading
import time

import pytest

from railway_engine.models.settings import load_settings, Settings
from railway_engine.runtime.loop.ports import ModelOptions, Ports, TurnFailure
from railway_engine.skills.registry import load_registry
from railway_engine.skills.selection import Selection
from railway_engine.skills.run import SkillRun


def test_evaluation_overrides_are_host_only_and_closed():
    fields = ModelOptions.__dataclass_fields__
    assert {'evaluation_settings', 'role_override', 'priority_override'} <= fields.keys()
    for changes in (dict(role_override='analyst'), dict(priority_override='interactive'), dict(role_override='eval.case')):
        with pytest.raises(ValueError):
            ModelOptions('hosted', Path('qualification.json'), {}, 'test', **changes)


class RecordingGateway:
    def __init__(self):
        self.settings = load_settings()
        self.calls = []
        self.planning_qualified = True
    def complete(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return {'output': None, 'tool_call': None}


def run(gateway, options=None):
    registry = load_registry()
    skill = registry.skills['statistics']
    skill = replace(skill, manifest=dict(skill.manifest, status='active'))
    selected = SkillRun(Selection(skill, registry.digest, 'statistics', 'direct', 'test'))
    ports = Ports(None, None, None, gateway, evidence_url='', workspace_url='', cancel=threading.Event(),
                  deadline=time.monotonic() + 45, model_options=options)
    ports.skill_run = selected
    return ports


def test_phase_and_evaluation_role_changes_preserve_model_inputs():
    assert 'phase' in __import__('inspect').signature(Ports.complete).parameters
    ordinary = RecordingGateway()
    ports = run(ordinary)
    tools = ports.skill_run.definitions()
    message = [{'role': 'user', 'content': 'question'}]
    context = {'agent_run_id': 'run'}
    asyncio.run(ports.complete(message, tools, context, 2, phase='repair', tool_choice='required'))
    assert ordinary.calls[0][0][0] == 'repair'
    assert ordinary.calls[0][1]['tool_choice'] == 'required'
    settings = Settings(deepcopy(load_settings().data)); settings.data['version'] += '.agentic-eval-2'
    options = ModelOptions('hosted', Path('qualification.json'), {}, 'test', evaluation_settings=settings,
                           role_override='eval.case', priority_override='batch')
    evaluation = RecordingGateway()
    asyncio.run(run(evaluation, options).complete(message, tools, context, 2, phase='repair', tool_choice='required'))
    normal_args, normal_kwargs = ordinary.calls[0]
    eval_args, eval_kwargs = evaluation.calls[0]
    assert eval_args[0] == 'eval.case' and eval_args[-1] == 'batch'
    assert normal_args[1:-1] == eval_args[1:-1]
    assert normal_kwargs['prompt_version'] == eval_kwargs['prompt_version']
    assert normal_kwargs['max_output_tokens'] == eval_kwargs['max_output_tokens']


def test_unqualified_planning_stops_before_dispatch():
    assert 'phase' in __import__('inspect').signature(Ports.complete).parameters
    gateway = RecordingGateway(); gateway.planning_qualified = False
    ports = run(gateway)
    with pytest.raises(TurnFailure, match='qualification'):
        asyncio.run(ports.complete([], ports.skill_run.definitions(), {'agent_run_id': 'run'}, 1, phase='plan', tool_choice='required'))
    assert not gateway.calls


def test_legacy_scripted_port_keeps_interactive_priority_without_new_settings():
    gateway = RecordingGateway()
    del gateway.settings
    ports = Ports(None, None, None, gateway, evidence_url='', workspace_url='',
                  cancel=threading.Event(), deadline=time.monotonic() + 45)
    asyncio.run(ports.complete([], [], {'agent_run_id': 'run'}, 1))
    assert gateway.calls[0][0][0] == 'analyst'
    assert gateway.calls[0][0][-1] == 'interactive'
