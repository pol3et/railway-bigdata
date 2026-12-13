"""A stopped producer must never recover or publish an unapproved change."""
import asyncio
import pytest
from railway_engine.api.stream.projection import client_part
from railway_engine.runtime.lifecycle import produce
from tests.engine.ES.fixtures import exercise, rescale, head, accept_proposal


def proposed(db, selected):
    seed, sel = selected
    result = exercise(db, seed, 'Index to 2010; show estimates', [sel], [
        ('step_rescale', rescale(sel['widget_id'])),
    ], finalize=False, journal=False)
    assert result['events'][-1]['data']['status'] == 'awaiting_approval'
    assert not any(e['type']=='data-widget' for e in result['events'])
    assert head(db,seed,sel['widget_id'])['spec']['version']==1
    return result, sel['widget_id']


def test_live_lifecycle_stores_approval_pause_without_a_widget_receipt(db,selected):
    result,wid=proposed(db,selected)
    async def runtime(*args,**kwargs):
        for event in result['events']:yield event
    asyncio.run(produce(result['store'],runtime,result['admission'],asyncio.Event()))
    events=[r['event'] for r in result['store'].read(result['ctx']['agent_run_id'])['events']]
    assert events[-1]['data']['status']=='awaiting_approval'
    assert not any(e['type']=='data-widget' for e in events)
    client_part(events[-1])
    accept_proposal(db,result)
    assert head(db,result['ctx'],wid)['spec']['version']==2


@pytest.mark.parametrize('journaled',[0,1])
def test_recovery_cannot_publish_proposal_but_person_can_still_accept(db,selected,journaled):
    result,wid=proposed(db,selected)
    store,ctx=result['store'],result['ctx']
    for event in result['events'][:journaled]:store.append(ctx,event)
    db.execute("UPDATE conv.run_control SET heartbeat_at=clock_timestamp()-interval '20 seconds' WHERE run_id=%s",(ctx['agent_run_id'],))
    store.reconcile()
    events=[r['event'] for r in store.read(ctx['agent_run_id'])['events']]
    assert not any(e['type']=='data-widget' for e in events)
    assert head(db,ctx,wid)['spec']['version']==1
    client_part(events[-1])
    before=store.read(ctx['agent_run_id'])['events']
    store.reconcile()
    assert store.read(ctx['agent_run_id'])['events']==before
    accept_proposal(db,result)
    assert head(db,ctx,wid)['spec']['version']==2
