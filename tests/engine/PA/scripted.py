"""Explicit approval demo: a selected chart receives a fixed index-to-2010 plan."""
import json
from uuid import uuid4

from tests.engine.RL.smoke_cli import ScriptedTransport
from tests.engine.W.helpers import rescale
from tests.engine.ES.plans import INDEX


class ApprovalTransport(ScriptedTransport):
    def __call__(self, profile, payload, **bounds):
        user = next((m.get('content', '') for m in payload['input'] if m.get('role') == 'user'), '')
        try:
            data = json.loads(user)
        except (ValueError, TypeError):
            data = {}
        forced = payload.get('tool_choice')
        if forced == {'type': 'function', 'name': 'route_decision'} and data.get('selection'):
            name, args = 'route_decision', dict(skill_id='widget-edit', second_choice=None, lookups=[])
        elif forced == {'type': 'function', 'name': 'plan_edit'}:
            name, args = 'plan_edit', dict(operations=[INDEX])
        elif data.get('selected') and any(t.get('name') == 'step_rescale' for t in payload.get('tools', [])):
            name, args = 'step_rescale', rescale(data['selected']['widget_id'])
        else:
            return super().__call__(profile, payload, **bounds)
        return dict(tool_call=dict(name=name, arguments=args, call_id=str(uuid4())), output=None,
                    usage=dict(input=1, output=1, cached=0, cache_write=0, reasoning=0),
                    provider_request_id='scripted-approval', ttft=None)
