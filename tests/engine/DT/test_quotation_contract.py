"""The model supplies placeholders; the host owns quote bytes and citations."""
from copy import deepcopy

import pytest

from railway_engine.models.gateway import validate_tool_result
from .test_runtime import Ports, exercise


@pytest.fixture
def document_tools(window, stored, hit, draft, search_args, monkeypatch):
    captured = []
    original = Ports.complete

    async def complete(self, messages, tools, ctx, step):
        captured[:] = deepcopy(tools)
        return await original(self, messages, tools, ctx, step)

    monkeypatch.setattr(Ports, 'complete', complete)
    _, events = exercise(window, stored, hit, draft, search_args, 'direct_final')
    assert events[-1]['data']['status'] == 'completed'
    return captured


@pytest.mark.parametrize('text', [
    '{q1} (Audit, page 17; document 123)',
    'Audit: {q1}', '{q1} {q2}', '{q1}\n', 'Unchecked conclusion',
])
def test_document_model_contract_rejects_locator_and_prose(document_tools, draft, text):
    draft['claims'][0]['text'] = text
    reply = dict(tool_call=dict(name='final_answer', arguments=draft, call_id='quote'))
    with pytest.raises(ValueError, match='Invalid tool arguments'):
        validate_tool_result(reply, document_tools, None, None)


@pytest.mark.parametrize('ref', ['q1', 'q27'])
def test_placeholder_preserves_server_quote_and_host_citation(
        document_tools, draft, window, ref):
    from .test_quotes import validate
    from railway_engine.api.stream.display import resolve_document_display

    draft['claims'][0]['text'] = '{' + ref + '}'
    draft['claims'][0]['quote_refs'][0]['ref'] = ref
    reply = dict(tool_call=dict(name='final_answer', arguments=draft, call_id='quote'))
    validate_tool_result(reply, document_tools, None, None)
    checked = validate(draft, window)

    async def quote(pid, start, end, *, read_handles):
        return dict(text=window['text'], passage_id=pid, start=start, end=end,
                    offset_unit='unicode_code_point', evidence_ids=[window['evidence_id']])

    display = resolve_document_display(checked, quote, {'h_read': window})
    segment = display['claims'][0]['segments'][0]
    assert segment['text'].encode() == window['text'].encode()
    assert segment['ref'] == draft['claims'][0]['quote_refs'][0]
    assert segment['evidence_ids'] == [window['evidence_id']]
    assert draft['claims'][0]['text'] == '{' + ref + '}'


@pytest.mark.parametrize('text', ['{q1} (Audit, page 17)', 'Audit: {q1}'])
def test_locator_schema_repair_finishes_with_only_the_checked_quote(
        window, stored, hit, draft, search_args, monkeypatch, text):
    from railway_engine.runtime.loop.ports import TurnFailure

    original = Ports.complete
    rejected, feedback = [], []

    async def complete(self, messages, tools, ctx, step):
        reply = await original(self, messages, tools, ctx, step)
        if reply['tool_call']['name'] == 'final_answer':
            if not rejected:
                malformed = deepcopy(reply)
                malformed['tool_call']['arguments']['claims'][0]['text'] = text
                with pytest.raises(ValueError, match='Invalid tool arguments'):
                    validate_tool_result(malformed, tools, None, None)
                rejected.append(malformed)
                raise TurnFailure('INVALID_MODEL_OUTPUT', 'The model response failed its contract.',
                                  model_attempt_id='settled-locator-call', model_cost={'settled': 7})
            feedback.extend(messages)
            validate_tool_result(reply, tools, None, None)
        return reply

    monkeypatch.setattr(Ports, 'complete', complete)
    ports, events = exercise(window, stored, hit, draft, search_args, 'direct_final')
    assert len(rejected) == 1 and ports.model_calls == 4
    assert ports.calls == ['docs_search', 'docs_read', 'render_widget']
    assert events[-1]['data']['status'] == 'completed'
    assert events[-1]['data']['spend_micros'] == 7
    answer = next(e['data'] for e in events if e['type'] == 'data-answer')
    assert answer['claims'][0]['text'].encode() == window['text'].encode()
    assert any(m['role'] == 'system' and 'schema' in m['content'] for m in feedback)


def test_document_projection_keeps_shared_claim_contract_unchanged(document_tools, draft):
    from railway_engine.runtime.loop.service import definitions

    draft['claims'][0]['text'] = '{q1} (Audit, page 17)'
    reply = dict(tool_call=dict(name='final_answer', arguments=draft, call_id='shared'))
    validate_tool_result(reply, definitions(['final_answer']), None, None)
