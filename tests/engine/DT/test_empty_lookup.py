"""Document requests must reach lookup without pre-existing document coverage."""
import asyncio
import time
import pytest
from uuid import uuid4

from .test_runtime import Ports


def test_empty_collection_is_searched_before_a_specific_coverage_answer(window, stored, hit, draft, search_args):
    from railway_engine.runtime.loop.document import run
    from railway_engine.tools.evidence.documents import search_envelope
    class Empty(Ports):
        async def complete(self, messages, tools, c, step, **kwargs):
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


def test_empty_query_in_a_held_collection_can_be_refined(window, stored, hit, draft, search_args):
    from copy import deepcopy
    from railway_engine.runtime.loop.document import run
    from railway_engine.tools.evidence.documents import search_envelope
    class Refine(Ports):
        async def complete(self, messages, tools, c, step, **kwargs):
            self.model_calls += 1
            if step < 2:
                name = 'docs_search'
                args = dict(self.args, query='unmatched synthetic term' if step == 0 else 'railway')
            elif step == 2:
                name = 'docs_read'
                args = dict(passage_id=self.window['passage_id'], document_id=None, page=None, offset=0, max_chars=1500)
            else:
                name, args = 'final_answer', deepcopy(self.draft)
                args['widget_refs'] = []
            return dict(cost=dict(settled=0),tool_call=dict(call_id='refine-'+str(step),name=name,arguments=args))
        async def tool(self, name, args, ctx):
            if name == 'docs_search' and args['query'] == 'unmatched synthetic term':
                self.calls.append(name)
                return search_envelope('h_empty',ctx['source_asof'],dict(hits=[],documents_considered=1,fetch_candidates=[],keyword_engine='builtin')),{}
            return await super().tool(name,args,ctx)
    async def exercise():
        ports=Refine(window,stored,hit,draft,search_args,'normal')
        context=dict(agent_run_id=str(uuid4()),conversation_id=str(uuid4()),source_asof='2026-11-16T00:00:00Z')
        events=[e async for e in run(ports,dict(message=dict(text='Quote the held audit')),context,asyncio.Event(),time.monotonic()+30)]
        assert events[-1]['data']['status']=='completed',events
        assert ports.calls==['docs_search','docs_search','docs_read','render_widget']
    asyncio.run(exercise())


@pytest.mark.parametrize('read_held',[False,True])
def test_typed_missing_edition_names_held_catalogue_without_substitution(window, stored, hit, draft, search_args,read_held):
    from copy import deepcopy
    from railway_engine.runtime.loop.document import run
    class MissingEdition(Ports):
        async def freeze(self,c,**kwargs):
            result=await super().freeze(c,**kwargs)
            result['document_selection']=dict(searched_documents=1,total_documents=1,considered=[
                dict(document_id=window['document_id'],title='ERA railway safety report 2022')])
            return result
        async def complete(self,messages,tools,c,step,**kwargs):
            if read_held and step<2:
                return await super().complete(messages,tools,c,step)
            self.model_calls+=1
            args=deepcopy(self.draft)
            args.update(claims=[],document_outcome='not_held',related_document_ids=[window['document_id']])
            return dict(cost=dict(settled=0),tool_call=dict(call_id='missing',name='final_answer',arguments=args))
    async def exercise():
        ports=MissingEdition(window,stored,hit,draft,search_args,'normal')
        context=dict(agent_run_id=str(uuid4()),conversation_id=str(uuid4()),source_asof='2026-11-16T00:00:00Z')
        request=dict(message=dict(text='Quote the ERA railway safety report for 2030; do not substitute an earlier report'))
        events=[e async for e in run(ports,request,context,asyncio.Event(),time.monotonic()+30)]
        assert events[-1]['data']['finish_reason']=='DOCUMENT_NOT_HELD'
        assert ports.model_calls==(3 if read_held else 1)
        assert ports.calls==(['docs_search','docs_read'] if read_held else [])
        answer=next(e['data'] for e in events if e['type']=='data-answer')
        assert not answer['claims']
        note=' '.join(answer['limitations'])
        assert 'not held' in note and 'ERA railway safety report 2022' in note
    asyncio.run(exercise())
