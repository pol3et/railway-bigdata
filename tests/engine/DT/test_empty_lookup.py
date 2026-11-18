"""Document requests must reach lookup without pre-existing document coverage."""
import asyncio
import time
from uuid import uuid4

from .test_runtime import Ports


def test_empty_collection_is_searched_before_a_specific_coverage_answer(window, stored, hit, draft, search_args):
    from railway_engine.runtime.loop.document import run
    from railway_engine.tools.evidence.documents import search_envelope
    class Empty(Ports):
        async def complete(self, messages, tools, c, step):
            self.model_calls += 1
            return dict(cost={'settled':0}, tool_call=dict(call_id='lookup', name='docs_search',
                arguments=self.args | dict(query='Koralmbahn audit', document_id=None)))
        async def tool(self, name, args, ctx):
            assert name == 'docs_search'
            self.calls.append(name)
            return search_envelope('h_empty', ctx['source_asof'], dict(hits=[], documents_considered=0,
                fetch_candidates=[], keyword_engine='builtin')), {}
    async def exercise():
        ports=Empty(window,stored,hit,draft,search_args,'empty')
        context=dict(agent_run_id=str(uuid4()),conversation_id=str(uuid4()),source_asof='2026-11-16T00:00:00Z')
        request=dict(message=dict(text='Quote the Koralmbahn audit'),selection=[],answer_to=None)
        events=[e async for e in run(ports,request,context,asyncio.Event(),time.monotonic()+30)]
        assert ports.calls==['docs_search']
        answer=next(e['data'] for e in events if e['type']=='data-answer')
        assert answer['coverage'][0]['state']=='not_covered'
        assert 'Koralmbahn audit' in answer['coverage'][0]['detail']
        assert not answer['claims'] and not answer['widget_refs']
        assert 'search' in ' '.join(answer['limitations']).lower()
    asyncio.run(exercise())
