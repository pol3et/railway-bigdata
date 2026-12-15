"""Real bundle/request/gateway admission; no paid provider or database needed."""
import asyncio
from copy import deepcopy
import json
from pathlib import Path
import time
from types import SimpleNamespace

import pytest

from railway_engine.models import Gateway, load_settings
from railway_engine.models.composition import resolve_profile
from railway_engine.models.gateway import input_token_bound
from railway_engine.runtime.loop.observation import ObservationBuilder
from railway_engine.runtime.loop.planning import plan_statistics
from railway_engine.runtime.loop.ports import Ports
from railway_engine.runtime.loop.turn_state import BudgetedPorts, TurnState
from railway_engine.skills.registry import default_registry
from railway_engine.skills.run import SkillRun
from railway_engine.skills.selection import Selection

FIXTURE = Path(__file__).resolve().parents[2]/'fixtures/RL/live-statistics-context.json'
CONTEXT = {'agent_run_id': '00000000-0000-4000-8000-000000000001'}


class RequestRecorded(BaseException):
    """Stop immediately at the provider boundary, after all admission checks."""


@pytest.fixture
def recording_gateway(monkeypatch):
    from railway_engine.models import bounded_io
    requests, operations = [], []

    class OfflineIO:
        def __init__(self, *args, **kwargs): pass
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def call(self, operation, payload):
            operations.append(operation)
            if operation == 'reserve':
                return dict(attempt_id='00000000-0000-4000-8000-000000000002', admitted=True, reserved=0, reason='admitted')
            if operation == 'finish': return {'settled': 0}
            if operation == 'store': return 'a'*64

    def transport(profile, payload, **bounds):
        requests.append(deepcopy(payload))
        raise RequestRecorded()

    # Only I/O is replaced. Request assembly, role/priority/output/profile/health
    # checks, capacity sizing and the call to the recording transport are real.
    monkeypatch.setattr(bounded_io, 'BoundedIO', OfflineIO)
    profile = resolve_profile({'RAIL_MODEL_PROFILE':'hosted', 'RAIL_HOSTED_API_KEY':'synthetic-not-sent'})
    profile.capabilities.update(tool_calling=True, named_tool_choice=True)
    gateway = Gateway(None, None, load_settings(), profile, workspace_id='offline',
                      source_id='offline', transport=transport)
    gateway._io_config = lambda **kwargs: {}
    gateway.planning_qualified = gateway.routing_qualified = gateway.summary_qualified = True
    return gateway, requests, operations


def selected(ident):
    registry = default_registry()
    return SkillRun(Selection(registry.active[ident], registry.digest, ident, 'direct', 'admission-test'))


def live_planning(gateway, *, question=None):
    fixture = json.loads(FIXTURE.read_text())
    turn = TurnState(deadline=time.monotonic()+45, cancel=asyncio.Event())
    raw = Ports(None, None, None, gateway, evidence_url='', workspace_url='',
                deadline=turn.deadline, cancel=turn.cancel)
    raw.skill_run = selected('statistics')
    async def catalogue(ctx):
        return SimpleNamespace(catalogue=fixture['catalogue'], lookup_data={},
                               lookup_sha256=fixture['lookup_sha256'])
    raw.planning_context = catalogue
    observation = ObservationBuilder(CONTEXT['agent_run_id'], turn, heard=fixture['question'])
    async def run():
        return await plan_statistics(BudgetedPorts(raw, turn),
            {'message': {'text': question or fixture['question']}, 'selection': []}, CONTEXT,
            turn=turn, observation=observation, skill_run=raw.skill_run,
            trusted_context={}, route_lookups=fixture['route_lookups'])
    return run, raw, turn, observation


def test_real_statistics_request_reaches_transport(recording_gateway):
    gateway, requests, operations = recording_gateway
    run, _, _, _ = live_planning(gateway)
    with pytest.raises(RequestRecorded):
        asyncio.run(run())
    assert len(requests) == 1 and operations.count('reserve') == 1
    assert input_token_bound(requests[0]) <= gateway.profile.capabilities['input_token_upper_bound']
    assert {'submit_plan', 'ask_user', 'decline'} <= {t['name'] for t in requests[0]['tools']}
    assert 'Hungary' in json.dumps(requests[0])
    # Compact transport must retain every catalogue row and recipe example.
    from railway_engine.runtime.loop.planning import metadata
    fixture = json.loads(FIXTURE.read_text())
    payload = requests[0]
    assert any(m.get('content') == selected('statistics').instructions for m in payload['input'])
    context = next(json.loads(m['content']) for m in payload['input']
                   if m.get('content', '').startswith('{"catalogue"'))
    assert context['catalogue'] == metadata(fixture['catalogue'])
    assert context['recipes'] == list(selected('statistics').skill.recipes)


def test_real_statistics_request_retains_unicode_and_repair_headroom(recording_gateway):
    gateway, requests, _ = recording_gateway
    run, _, _, _ = live_planning(gateway, question='🚆'*20000)
    with pytest.raises(RequestRecorded):
        asyncio.run(run())
    payload = requests[0]
    # Two bounded repair responses plus feedback; never relax gateway sizing.
    payload['input'].extend([{'role':'assistant', 'content':'🚆'*2048},
                             {'role':'system', 'content':'Repair: '+'x'*4096}] * 2)
    assert next(m['content'] for m in payload['input'] if m['role'] == 'user') == '🚆'*20000
    assert input_token_bound(payload) <= gateway.profile.capabilities['input_token_upper_bound'] - 3072


def test_oversized_input_still_refuses_before_io(recording_gateway):
    from railway_engine.models import ModelUnavailable
    gateway, requests, operations = recording_gateway
    with pytest.raises(ModelUnavailable, match='conservative input capacity'):
        gateway.complete('analyst', [dict(role='user', content='🚆'*100000)], None,
                         None, None, {'step':'oversized'}, 'interactive')
    assert not requests and not operations


@pytest.mark.parametrize('ident', [s.id for s in default_registry().active.values()
                                 if s.manifest['limits']['model_calls']])
def test_active_skill_bundle_fits_hosted_pre_admission(recording_gateway, ident):
    gateway, requests, _ = recording_gateway
    fixture = json.loads(FIXTURE.read_text())
    skill = selected(ident)
    ports = Ports(None, None, None, gateway, evidence_url='', workspace_url='',
                  deadline=time.monotonic()+45, cancel=asyncio.Event())
    ports.skill_run = skill
    # Full current bundle plus the captured public catalogue/route results. The
    # statistics regression above additionally exercises its production assembler.
    messages = [dict(role='system', content=skill.instructions),
                dict(role='user', content=fixture['question']),
                dict(role='system', content=json.dumps(dict(catalogue=fixture['catalogue'],
                    recipes=list(skill.skill.recipes), route_lookups=fixture['route_lookups'])))]
    for phase in (('plan', 'repair') if skill.skill.manifest['schema_version']=='skill/2' else (None,)):
        with pytest.raises(RequestRecorded):
            asyncio.run(ports.complete(messages, skill.definitions(), CONTEXT, 0,
                                       phase=phase, tool_choice='required'))
    assert all(input_token_bound(p) <= gateway.profile.capabilities['input_token_upper_bound'] for p in requests)
