"""Replay strict gateway rejection before repairing a checked quotation."""
from copy import deepcopy

import pytest

from railway_engine.models.gateway import validate_tool_result
from railway_engine.runtime.loop.ports import TurnFailure
from .test_runtime import Ports, exercise


def rejecting_final(monkeypatch, *, failures=1, settled=7, code='INVALID_MODEL_OUTPUT', poison=False,
                    extra_path='answer'):
    original = Ports.complete
    rejected, feedback = [], []

    async def complete(self, messages, tools, ctx, step, **kwargs):
        reply = await original(self, messages, tools, ctx, step)
        call = reply['tool_call']
        if call['name'] == 'final_answer':
            if len(rejected) < failures:
                bad = deepcopy(reply)
                target = bad['tool_call']['arguments']
                if extra_path in ('claim', 'quote'): target = target['claims'][0]
                if extra_path == 'quote': target = target['quote_refs'][0]
                target.update(undeclared='originals', note='')
                with pytest.raises(ValueError, match='Invalid tool arguments'):
                    validate_tool_result(bad, tools, None, None)
                rejected.append(bad)
                raise TurnFailure(code, 'The model response failed its contract.',
                                  model_attempt_id='settled-rejected-call',
                                  model_cost={'settled': settled, 'reserved': 100})
            feedback.extend(deepcopy(messages))
            if poison:
                call['arguments']['claims'][0]['quote_refs'][0]['end'] += 1
            validate_tool_result(reply, tools, None, None)
        return reply

    monkeypatch.setattr(Ports, 'complete', complete)
    return rejected, feedback


@pytest.mark.parametrize('extra_path', ['answer', 'claim', 'quote'])
@pytest.mark.parametrize('mode,calls', [('direct_final', 4), ('normal', 5)])
def test_schema_rejected_extra_fields_get_one_repair_without_losing_quote(
        window, stored, hit, draft, search_args, monkeypatch, extra_path, mode, calls):
    rejected, feedback = rejecting_final(monkeypatch, extra_path=extra_path)
    ports, events = exercise(window, stored, hit, draft, search_args, mode)
    assert events[-1]['data']['status'] == 'completed', events
    assert events[-1]['data']['spend_micros'] == 7
    assert len(rejected) == 1 and ports.model_calls == calls
    assert ports.calls == ['docs_search', 'docs_read', 'render_widget']
    answer = next(e['data'] for e in events if e['type'] == 'data-answer')
    assert answer['claims'][0]['text'] == window['text']
    assert any(m['role'] == 'system' and 'schema' in m['content'] for m in feedback)
    assert all('basis' not in str(e['data'].get('claims', [])) for e in events)


@pytest.mark.parametrize('settled,code,failures,calls', [
    (None, 'INVALID_MODEL_OUTPUT', 1, 3),
    (7, 'MODEL_UNAVAILABLE', 1, 3),
    (7, 'INVALID_MODEL_OUTPUT', 2, 4),
])
def test_repair_is_bounded_and_requires_known_usage(
        window, stored, hit, draft, search_args, monkeypatch, settled, code, failures, calls):
    rejected, _ = rejecting_final(monkeypatch, failures=failures, settled=settled, code=code)
    ports, events = exercise(window, stored, hit, draft, search_args, 'direct_final')
    assert events[-1]['data']['status'] != 'completed'
    assert ports.model_calls == calls
    assert not any(e['type'] == 'data-widget' for e in events)
    assert not any(e['type'] == 'data-answer' and e['data']['claims'] for e in events)


def test_repaired_offsets_still_need_the_original_read_authority(
        window, stored, hit, draft, search_args, monkeypatch):
    rejecting_final(monkeypatch, poison=True)
    ports, events = exercise(window, stored, hit, draft, search_args, 'direct_final')
    assert ports.model_calls == 4
    assert events[-1]['data']['status'] != 'completed'
    assert not any(e['type'] == 'data-answer' and e['data']['claims'] for e in events)
