"""Host-owned scope disclosures; model prose is never answer evidence."""
from copy import deepcopy


def scope_answer(question, *, missing_measure=None, proven=False):
    # This is an explicitly attributed request, not a measured result. The
    # model cannot introduce numbers, causes or quotations through its reason.
    span = question
    note = f'I cannot answer “{span[:120]}” from the held railway evidence and supported operations.'
    # Only host-authored reasons (such as a checked missing-measure label) enter
    # here. Free-form decline prose remains in the trace, never in the answer.
    if missing_measure:
        reason = missing_measure+' is not held in the current railway data.'
        if len(reason) <= 200:
            note = reason
    return dict(status='partial', reason=None, answer_type='coverage', claims=[], verdicts=[],
        coverage=[dict(scope=span[:240], state='not_covered' if missing_measure or proven else 'insufficient_evidence', detail=note, fetch_candidates=[])],
        widget_refs=[], limitations=[note, 'Name the railway measure, country or document you want to investigate.'],
        question=None, next_actions=[])


async def publish(ports, request, ctx, answer, options, compile_context, *, turn):
    from .chips import caller, publish_reading, stored_call
    from .questions import question_offers
    if options:
        answer = deepcopy(answer)
        answer['limitations'][1] = 'The checked rail choices below are alternatives; they do not answer the original request.'
        anchor, choices = question_offers(options[:2])
        _, events = await publish_reading(ports, request, ctx, anchor, choices, compile_context,
            turn=turn, question='Would you like one of these checked rail alternatives?',
            answer=deepcopy(answer), alternatives_only=True)
        return events
    def save():
        from railway_engine.api.stream.ask_store import AskStore
        from railway_engine.api.stream.display import resolve_display
        store = AskStore(ports.api)
        with store.transaction(caller(request, ctx, turn)):
            event = turn.event('data-answer', answer, 'a:'+ctx['agent_run_id'])
            store.sql('stream_append', ctx, event, resolve_display(answer, lambda handle: None))
            return [event]
    return await stored_call(ports, turn, save)
