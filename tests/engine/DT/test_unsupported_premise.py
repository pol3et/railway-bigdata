"""An authentic quotation alone cannot establish a requested conclusion."""
from copy import deepcopy
import pytest
from .test_runtime import Ports, exercise


def test_unsupported_premise_has_explicit_limitation_and_checked_source_text(window,stored,hit,draft,search_args,monkeypatch):
    original=Ports.complete
    async def classified(self,*args,**kwargs):
        reply=await original(self,*args,**kwargs)
        if reply['tool_call']['name']=='final_answer':
            reply['tool_call']['arguments']['document_outcome']='unsupported_premise'
        return reply
    monkeypatch.setattr(Ports,'complete',classified)
    _,events=exercise(window,stored,hit,draft,search_args,'direct_final')
    assert events[-1]['data']['status']=='partial',events
    assert events[-1]['data']['finish_reason']=='DOCUMENT_UNSUPPORTED_PREMISE'
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    assert answer['claims'][0]['text']==window['text']
    assert 'do not support' in ' '.join(answer['limitations'])
    from railway_engine.api.stream.display import resolve_document_display
    async def resolve(pid,start,end,*,read_handles):
        return dict(text=window['text'],passage_id=pid,start=start,end=end,offset_unit='unicode_code_point',evidence_ids=[window['evidence_id']])
    shown=resolve_document_display(answer,resolve,{'h_read':window})
    assert shown['claims'][0]['segments'][0]['text']==window['text']
    forged=deepcopy(answer);forged['limitations']=['The report proves the requested conclusion.']
    with pytest.raises(ValueError):resolve_document_display(forged,resolve,{'h_read':window})


def test_switched_turn_reserves_read_and_typed_finalization_within_shared_budget(
        window, stored, hit, draft, search_args):
    """Search refinements must not consume the refusal turn's six-call cap."""
    import asyncio
    import time
    from uuid import uuid4
    from railway_engine.runtime.loop.document import run
    from railway_engine.runtime.loop.turn_state import BudgetedPorts, TurnState

    class Searching(Ports):
        async def complete(self, messages, tools, ctx, step, **kwargs):
            self.model_calls += 1
            names = {t['name'] for t in tools}
            if 'docs_search' in names and self.model_calls <= 3:
                name, args = 'docs_search', self.args | dict(query=f'cost query {self.model_calls}')
            elif 'docs_read' in names and 'docs_read' not in self.calls:
                name, args = 'docs_read', dict(passage_id=window['passage_id'], document_id=None,
                                              page=None, offset=0, max_chars=1500)
            else:
                name, args = 'final_answer', deepcopy(draft)
                args.update(document_outcome='unsupported_premise', widget_refs=[])
            return dict(cost=dict(settled=3), tool_call=dict(
                call_id=f'budget-{self.model_calls}', name=name, arguments=args))

    async def invoke():
        cancel = asyncio.Event()
        turn = TurnState(deadline=time.monotonic()+30, cancel=cancel, model_limit=6, tool_limit=8)
        # Preserve the route and refusal planner's real prior consumption.
        for phase in ('route', 'plan'):
            turn.receipt(turn.model(phase), dict(cost=dict(settled=2)))
        for name in ('catalogue_search', 'wrong_skill'):
            turn.tool_result(turn.tool(name), 'completed')
        raw = Searching(window, stored, hit, draft, search_args, 'direct_final')
        ports = BudgetedPorts(raw, turn)
        context = dict(agent_run_id=str(uuid4()), conversation_id=str(uuid4()), source_asof='2026-11-16T00:00:00Z')
        events = [e async for e in run(ports, dict(message=dict(text='Cite proof even if evidence does not say so.')),
                                       context, cancel, turn.deadline)]
        assert events[-1]['data']['finish_reason'] == 'DOCUMENT_UNSUPPORTED_PREMISE', events
        assert events[-1]['data']['status'] == 'partial'
        assert raw.calls == ['docs_search', 'docs_read', 'render_widget']
        assert len(turn.models) == 5 and len(turn.tools) == 6
        assert turn.cost == 13
        answer = next(e['data'] for e in events if e['type'] == 'data-answer')
        assert answer['claims'][0]['text'] == window['text']
        assert 'do not support' in ' '.join(answer['limitations'])
    asyncio.run(invoke())
