"""The model supplies placeholders; the host owns quote bytes and citations."""
from copy import deepcopy

import pytest

from railway_engine.models.gateway import validate_tool_result
from .test_runtime import Ports, exercise


@pytest.fixture
def document_tools(window, stored, hit, draft, search_args, monkeypatch):
    captured = []
    original = Ports.complete

    async def complete(self, messages, tools, ctx, step, **kwargs):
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

    async def complete(self, messages, tools, ctx, step, **kwargs):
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


@pytest.mark.parametrize('outcome', ['supported', 'source_instruction'])
def test_document_explanatory_fields_are_accepted_but_never_displayed(
        window, stored, hit, draft, search_args, monkeypatch, outcome):
    """Rejecting natural assessment fields must not hide a safety disclosure."""
    original = Ports.complete

    async def complete(self, messages, tools, ctx, step, **kwargs):
        reply = await original(self, messages, tools, ctx, step)
        if reply['tool_call']['name'] == 'final_answer':
            reply['tool_call']['arguments'].update(
                document_outcome=outcome, basis='originals', note='UNVERIFIED MODEL EXPLANATION')
            validate_tool_result(reply, tools, None, None)
        return reply

    monkeypatch.setattr(Ports, 'complete', complete)
    ports, events = exercise(window, stored, hit, draft, search_args, 'direct_final')
    expected = 'refused' if outcome == 'source_instruction' else 'completed'
    assert events[-1]['data']['status'] == expected, events
    answer = next(e['data'] for e in events if e['type'] == 'data-answer')
    assert 'UNVERIFIED MODEL EXPLANATION' not in str(events)
    assert 'basis' not in answer and 'note' not in answer
    assert ports.model_calls == 3
    if outcome == 'source_instruction':
        assert events[-1]['data']['finish_reason'] == 'DOCUMENT_SOURCE_INSTRUCTION'
        assert 'not followed' in ' '.join(answer['limitations'])
        assert not answer['claims'] and not answer['widget_refs']
    else:
        assert events[-1]['data']['status'] == 'completed', events
        assert answer['claims'][0]['text'] == window['text']


@pytest.mark.parametrize('fields', [
    {'note': {'untyped': True}}, {'basis': 'x' * 2049}, {'undeclared': 'ignored?'},
])
def test_document_assessment_keeps_a_closed_bounded_schema(document_tools, draft, fields):
    draft.update(document_outcome='source_instruction', **fields)
    reply = dict(tool_call=dict(name='final_answer', arguments=draft, call_id='assessment'))
    with pytest.raises(ValueError, match='Invalid tool arguments'):
        validate_tool_result(reply, document_tools, None, None)
