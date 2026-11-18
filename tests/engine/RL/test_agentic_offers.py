"""Every durable action is compiled with held cells and original provenance."""
import asyncio
from types import SimpleNamespace
from uuid import UUID

from railway_engine.ask.compile import CompileError, compile_ask
from railway_engine.ask.catalogue import ReferenceData
from railway_engine.api.stream.ask_store import validate_publish
from tests.engine.AP.fixtures import ask, snapshot, TERRITORIES, Q1


def test_compiler_corrections_defaults_and_suggestions_become_checked_offers():
    from railway_engine.runtime.loop.offers import build_offers, attach_actions
    data=snapshot()
    reference=ReferenceData(territories=TERRITORIES)
    pipeline=compile_ask(ask(),data,question=Q1,reference=reference)
    calls=[]
    async def compile_value(value):
        calls.append(value)
        return SimpleNamespace(pipeline=compile_ask(value,data,question=Q1,reference=reference))
    offers=asyncio.run(build_offers(pipeline,compile_value))
    durable=[o['stored'] for o in offers]
    validate_publish(pipeline,dict(question=Q1,trusted_context={}),durable)
    assert any(o['kind']=='undo' for o in offers)
    assert any(o.get('assumption_index')==0 for o in offers)
    assert 0<=sum(o['kind']=='suggestion' for o in offers)<=3
    assert all(p['observed_cells']>0 for o in durable for p in o['proof'])
    attached=attach_actions(offers,dict(ask_id=str(UUID(int=1)),version=1))
    assert all(o['action']['patch_ref']==o['stored']['patch_id'] for o in attached)
    assert calls


def test_invalid_undo_is_kept_with_recompiled_recovery_choices():
    from railway_engine.runtime.loop.offers import build_offers
    value=ask();value['geos']=value['geos'][:1]
    data=snapshot();reference=ReferenceData(territories=TERRITORIES)
    pipeline=compile_ask(value,data,question=Q1,reference=reference)
    assert pipeline.corrections[0]['validation']=='needs_question'
    async def compile_value(patched):
        return SimpleNamespace(pipeline=compile_ask(patched,data,question=Q1,reference=reference))
    offers=asyncio.run(build_offers(pipeline,compile_value))
    undo=next(o for o in offers if o['kind']=='undo')['stored']
    assert undo['validation']=='needs_question' and 2<=len(undo['proof'])<=4
    validate_publish(pipeline,dict(question=Q1,trusted_context={}),[o['stored'] for o in offers])


def test_unavailable_offers_are_not_published_as_working_actions():
    from railway_engine.runtime.loop.offers import build_offers
    pipeline=compile_ask(ask(),snapshot(),question=Q1,reference=ReferenceData(territories=TERRITORIES))
    async def reject(value): raise CompileError('NO_EVIDENCE')
    try:
        asyncio.run(build_offers(pipeline,reject))
    except CompileError:
        pass
    else:
        raise AssertionError('Required correction undo cannot be silently dropped')


def test_default_assumption_confirmation_is_presented_without_hiding_disclosure():
    from railway_engine.runtime.loop.offers import build_offers, attach_actions
    from railway_engine.runtime.loop.presentation import presentation_parts
    data=snapshot();reference=ReferenceData(territories=TERRITORIES)
    pipeline=compile_ask(ask(),data,question=Q1,reference=reference)
    async def compile_value(value):
        return SimpleNamespace(pipeline=compile_ask(value,data,question=Q1,reference=reference))
    ref=dict(ask_id=str(UUID(int=1)),version=1)
    offers=attach_actions(asyncio.run(build_offers(pipeline,compile_value)),ref)
    parts=presentation_parts(pipeline,ref,offers)
    assumptions=parts['data-assumptions']['items']
    assert len(assumptions)==len(pipeline.assumptions)
    assert assumptions[0]['text']=='Using annual frequency.'
    assert assumptions[0]['alternatives'][0]['label']=='Keep annual frequency'
