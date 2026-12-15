"""Document drafts must cross the named-tool gateway, never a JSON-text parser."""
from copy import deepcopy
import json

import pytest

from railway_engine.models.gateway import validate_tool_result
from railway_engine.runtime.loop.ports import TurnFailure
from .test_runtime import Ports, exercise


@pytest.mark.parametrize('ignore_choice', [False, True])
def test_text_final_is_prevented_or_repaired_as_a_tool_call(
        window, stored, hit, draft, search_args, monkeypatch, ignore_choice):
    original = Ports.complete
    missing = []

    async def complete(self, messages, tools, ctx, step, **kwargs):
        reply = await original(self, messages, tools, ctx, step)
        if reply['tool_call']['name'] == 'final_answer':
            choice = kwargs.get('tool_choice')
            if not choice or (ignore_choice and not missing):
                # Reproduce the provider's doc-4 message-only response.
                reply = dict(output=json.dumps(draft), tool_call=None,
                             provider_items=[dict(type='message')], cost=dict(settled=7))
                try:
                    validate_tool_result(reply, tools, choice, None)
                except ValueError:
                    missing.append(deepcopy(reply))
                    raise TurnFailure('INVALID_MODEL_OUTPUT', 'Required tool missing.',
                                      model_cost=dict(settled=7))
            else:
                validate_tool_result(reply, tools, choice, None)
        return reply

    monkeypatch.setattr(Ports, 'complete', complete)
    ports, events = exercise(window, stored, hit, draft, search_args, 'direct_final')
    assert events[-1]['data']['status'] == 'completed', events
    assert ports.model_calls == (4 if ignore_choice else 3)
    assert events[-1]['data']['spend_micros'] == (7 if ignore_choice else 0)
    assert ports.calls == ['docs_search', 'docs_read', 'render_widget']
    answer = next(e['data'] for e in events if e['type'] == 'data-answer')
    assert answer['claims'][0]['text'] == window['text']


def test_repeated_text_final_never_becomes_an_answer(
        window, stored, hit, draft, search_args, monkeypatch):
    original = Ports.complete

    async def complete(self, messages, tools, ctx, step, **kwargs):
        reply = await original(self, messages, tools, ctx, step)
        if reply['tool_call']['name'] == 'final_answer':
            raise TurnFailure('INVALID_MODEL_OUTPUT', 'Required tool missing.',
                              model_cost=dict(settled=7))
        return reply

    monkeypatch.setattr(Ports, 'complete', complete)
    ports, events = exercise(window, stored, hit, draft, search_args, 'direct_final')
    assert ports.model_calls == 4
    assert events[-1]['data']['finish_reason'] == 'INVALID_MODEL_OUTPUT'
    assert events[-1]['data']['spend_micros'] == 14
    assert not any(e['type'] == 'data-answer' and e['data']['claims'] for e in events)
