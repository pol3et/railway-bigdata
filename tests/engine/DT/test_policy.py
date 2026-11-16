import asyncio
import time
from uuid import uuid4
from tests.engine.DT.test_runtime import Ports
from railway_engine.runtime.loop.policy import EvaluationPolicy


def test_document_route_honors_frozen_claim_ablation(window,stored,hit,draft,search_args):
    from railway_engine.runtime.loop.document import run
    async def exercise(arm):
        p=Ports(window,stored,hit,draft,search_args,'poison')
        p.evaluation_policy=EvaluationPolicy(arm,arm=='engine',arm=='engine','a'*64)
        c=dict(agent_run_id=str(uuid4()),conversation_id=str(uuid4()),source_asof='2026-11-17T00:00:00Z')
        return [e async for e in run(p,dict(message=dict(text='Quote the audit'),selection=[],answer_to=None),c,asyncio.Event(),time.monotonic()+30)]
    guarded=asyncio.run(exercise('engine'));bounded=asyncio.run(exercise('bounded'))
    assert guarded[-1]['data']['status']=='partial'
    assert bounded[-1]['data']['status']=='completed'
    assert next(e['data'] for e in bounded if e['type']=='data-answer')['claims'][0]['text']=='unchecked verdict'
