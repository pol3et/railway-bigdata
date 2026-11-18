"""Deterministic boundary replay captured before the E1 refactor (no providers)."""
import asyncio
from copy import deepcopy
from dataclasses import asdict
import hashlib
import json
from pathlib import Path
import time
from uuid import UUID

from railway_engine.runtime.loop.ports import TurnFailure
from railway_engine.runtime.loop.service import Loop
from tests.engine.RL.test_explain import catalogue_metadata, saved, pin

ROOT = Path(__file__).resolve().parents[3]
BASELINE = ROOT / 'tests/fixtures/skills/replay.json'


def ident(n):
    return str(UUID(int=n))


CASES = {
    'capability': ('What can I research?', False, False),
    'capability_selected': ('help', True, False),
    'sources': ('What sources support this comparison?', True, False),
    'sources_missing_selection': ('What sources support this chart?', False, False),
    'edit': ('Index to 2010', True, False),
    'edit_missing_selection': ('Index to 2010', False, False),
    'undo': ('undo', True, False),
    'pending_answer': ('published_eu', False, True),
    'pending_beats_help': ('help', True, True),
    'pending_beats_undo': ('undo', True, True),
    'document_question': ('What does the audit report say about costs?', False, False),
    'document_choice': ('document:' + ident(12), False, True),
    'document_choice_selected': ('document:' + ident(12), True, True),
    'project': ("What do accepted sources report about Rail Link's cost?", False, False),
    'project_narrow': ('What is the cost of Rail Link?', False, False),
    'statistics': ('Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014', False, False),
    'lookup': ('Annual rail passenger-kilometres in Austria in 2010', False, False),
    'explanation': ('Why did freight in Austria fall in 2009?', False, False),
    'explanation_selected': ('Why did it fall in 2009?', True, False),
    'unsupported': ('Tell me about the weather', False, False),
}


class ReplayPorts:
    def __init__(self):
        self.calls = []
        self.prefixes = []
        self.manifest_handle = 'h_manifest'
        self.deadline = time.monotonic() + 45
        self.widget_reads=0
        self.full = saved()
        self.full['spec']['id'] = ident(11)

    def check(self, *args): pass

    async def catalogue(self, context):
        self.calls.append('catalogue')
        return catalogue_metadata()

    async def report_widgets(self, context, report_id): return []

    async def widget(self, context, widget_id, version):
        self.calls.append('widget')
        # A stale pin exercises the selected edit branch before any mutation.
        full = deepcopy(self.full)
        self.widget_reads+=1
        full['spec']['version'] = 1 if self.widget_reads==1 else 2
        return full

    async def saved_query(self, context, source):
        return dict(binding=dict(binding_id='eurostat.rail_go_total.ths_t', publisher_id='eurostat', unit='THS_T'), manifest='saved')

    async def resume(self, *args):
        self.calls.append('resume')
        raise TurnFailure('EDIT_SCOPE_UNAVAILABLE', 'Synthetic pending choice is no longer available.')

    async def record(self, context, seq, name, args):
        self.calls.append(name)
        return context | dict(tool_call_id=ident(100+seq))

    async def freeze(self, *args, **kwargs):
        self.calls.append('freeze')
        return dict(representations=dict(documents=[ident(12)]))

    def observe(self,record):pass

    async def planning_context(self,context):
        from types import SimpleNamespace
        return SimpleNamespace(catalogue=catalogue_metadata(),lookup_sha256='a'*64,lookup_data={})

    async def project_candidates(self, context, name):
        self.calls.append('project_candidates')
        return [dict(project_id=ident(13))]

    async def freeze_project(self, *args):
        self.calls.append('freeze_project')
        return {}

    async def complete(self, messages, tools, context, step, **kwargs):
        self.calls.append('complete')
        # Pin every byte of model-visible messages and tool schemas/descriptions.
        self.prefixes.append(hashlib.sha256(json.dumps(dict(messages=messages, tools=tools), sort_keys=True).encode()).hexdigest())
        return dict(cost=dict(settled=0), tool_call=dict(name='not_a_tool', arguments={}, call_id='synthetic'))


async def replay(name):
    question, selected, pending = CASES[name]
    ports = ReplayPorts()
    routes={'capability':'capabilities','capability_selected':'capabilities','sources':'source-inspect',
        'sources_missing_selection':'refusal','edit':'widget-edit','edit_missing_selection':'refusal',
        'undo':'widget-undo','document_question':'document-question','project':'project-finding',
        'project_narrow':'project-finding','statistics':'statistics','lookup':'statistics',
        'explanation':'explain-change','explanation_selected':'explain-change','unsupported':'refusal'}
    from .routing_support import routed_ports
    routed_ports(ports,routes.get(name,'refusal'))
    context = dict(workspace_id=ident(1), user_id=ident(2), conversation_id=ident(3), agent_run_id=ident(4),
                   task_id=ident(5), turn_id=ident(5), tool_call_id=None, idempotency_key='skill-replay', origin='chat',
                   base_version=None, task=None, source_asof='2026-11-16T00:00:00Z', system_asof='2026-11-16T00:00:00Z')
    request = dict(conversation_id=ident(3), client_request_id='skill-replay', message=dict(id=ident(6), text=question),
                   selection=[pin(ports.full)] if selected else [], answer_to=ident(7) if pending else None, report_id=None)
    events = [e async for e in Loop(ports).run(ident(1), ident(3), request, context=context, cancel=asyncio.Event(), deadline=ports.deadline)]
    for event in events:
        if event['type'] == 'data-progress':
            event['data']['elapsed_ms'] = 0
        if event['type'] == 'data-run':
            event['data']['latency_ms'] = 0
            if event['data']['first_widget_ms'] is not None: event['data']['first_widget_ms'] = 0
    return dict(events=events, calls=ports.calls, prefixes=ports.prefixes, route_calls=len(ports.route_calls))


def capture():
    return {name: asyncio.run(replay(name)) for name in CASES}


if __name__ == '__main__':
    BASELINE.parent.mkdir(parents=True, exist_ok=True)
    BASELINE.write_text(json.dumps(capture(), indent=2) + '\n')
