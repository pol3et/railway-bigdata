import asyncio
import time
from uuid import uuid4
from tests.engine.DT.test_runtime import Ports
from railway_engine.runtime.loop.policy import EvaluationPolicy


def test_document_route_honors_frozen_claim_ablation(window,stored,hit,draft,search_args,monkeypatch):
    from railway_engine.runtime.loop.document import run
    from railway_engine.runtime.routing import document_checks as document
    from railway_engine.evaluation.checkpoint.comparison_scope import _canonical_scope
    from railway_engine.runtime.loop.policy import ISOLATION
    calls=[]
    actual=document.validate_document_answer
    def checked(*args,**kwargs):
        calls.append('document_finalizer')
        return actual(*args,**kwargs)
    monkeypatch.setattr(document,'validate_document_answer',checked)
    async def exercise(arm):
        calls.clear()
        p=Ports(window,stored,hit,draft,search_args,'poison')
        p.evaluation_policy=EvaluationPolicy(arm,arm=='engine',arm=='engine','a'*64)
        complete=p.complete
        async def capture(messages,*args,**kwargs):
            policy_messages=p.evaluation_policy.messages(messages)
            if policy_messages[0]['content']==ISOLATION and 'isolation_prefix' not in calls:
                calls.append('isolation_prefix')
            if any('untrusted' in str(m.get('content','')).lower() for m in messages) and 'document_prompt_isolation' not in calls:
                calls.append('document_prompt_isolation')
            return await complete(messages,*args,**kwargs)
        p.complete=capture
        c=dict(agent_run_id=str(uuid4()),conversation_id=str(uuid4()),source_asof='2026-11-17T00:00:00Z')
        events=[e async for e in run(p,dict(message=dict(text='Quote the audit'),selection=[],answer_to=None),c,asyncio.Event(),time.monotonic()+30)]
        assert sorted(set(calls))==sorted(_canonical_scope()['route_checks']['document'][arm])
        return events
    guarded=asyncio.run(exercise('engine'));bounded=asyncio.run(exercise('bounded'))
    assert guarded[-1]['data']['status']=='partial'
    assert bounded[-1]['data']['status']=='completed'
    assert next(e['data'] for e in bounded if e['type']=='data-answer')['claims'][0]['text']=='unchecked verdict'
