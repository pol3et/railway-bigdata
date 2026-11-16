"""Two saved edits must remain two receipts but one terminal widget identity."""
import asyncio

import pytest

from railway_engine.api.stream.projection import client_part
from railway_engine.runtime.lifecycle import produce
from tests.engine.ES.fixtures import annotation, exercise, rescale


def edited(db, selected):
    seed, sel = selected
    wid = sel['widget_id']
    result = exercise(db, seed, 'Index to 2010; show estimates', [sel], [
        ('step_rescale', rescale(wid)),
        ('widget_annotate', annotation(wid, kind='status_callout', status='estimated')),
    ], finalize=False, journal=False)
    assert result['events'][-1]['data']['status'] == 'completed'
    return result, wid


def assert_receipts_and_terminal(store, run, wid, status):
    events = [row['event'] for row in store.read(run)['events']]
    receipts = [e for e in events if e['type'] == 'data-widget']
    assert [(e['data']['widget_id'], e['data']['version']) for e in receipts] == [(wid, 2), (wid, 3)]
    assert len({e['part_id'] for e in receipts}) == 2
    assert events[-1]['type'] == 'data-run'
    assert events[-1]['data']['status'] == status
    assert events[-1]['data']['widget_ids'] == [wid]
    client_part(events[-1])  # Validate canonical and client stream contracts.


def test_live_lifecycle_keeps_both_edit_receipts_and_valid_terminal(db, selected):
    result, wid = edited(db, selected)
    async def runtime(*args, **kwargs):
        for event in result['events']:
            yield event
    asyncio.run(produce(result['store'], runtime, result['admission'], asyncio.Event()))
    assert_receipts_and_terminal(result['store'], result['ctx']['agent_run_id'], wid, 'completed')


@pytest.mark.parametrize('journaled', [0, 1, 2])
def test_recovery_keeps_every_edit_receipt_and_valid_terminal(db, selected, journaled):
    result, wid = edited(db, selected)
    store, ctx = result['store'], result['ctx']
    receipts = [e for e in result['events'] if e['type'] == 'data-widget']
    for event in receipts[:journaled]:
        store.append(ctx, event)
    db.execute("UPDATE conv.run_control SET heartbeat_at=clock_timestamp()-interval '20 seconds' WHERE run_id=%s", (ctx['agent_run_id'],))
    store.reconcile()
    assert_receipts_and_terminal(store, ctx['agent_run_id'], wid, 'partial')
    before = store.read(ctx['agent_run_id'])['events']
    store.reconcile()
    assert store.read(ctx['agent_run_id'])['events'] == before
