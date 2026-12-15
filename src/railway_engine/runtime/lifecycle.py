"""One durable producer lifecycle for HTTP and command-line hosts."""
import asyncio
from contextlib import aclosing
from datetime import UTC, datetime
import logging
import os
import time
import psycopg

from railway_engine.models.bounded_io import BoundedIO


def terminal(run, status, reason):
    return dict(seq=1, part_id='r:'+run, type='data-run', data=dict(
        status=status, finish_reason=reason, widget_ids=[], latency_ms=0,
        first_widget_ms=None, spend_micros=None, budget='reserved'))


async def call(io, operation, **payload):
    pending = asyncio.create_task(asyncio.to_thread(io.call, operation, payload))
    try:
        return await asyncio.shield(pending)
    except asyncio.CancelledError:
        io.close()
        await asyncio.gather(pending, return_exceptions=True)
        raise


async def maintenance(store, operation, *, deadline=None, **payload):
    deadline=time.monotonic()+45 if deadline is None else deadline
    with BoundedIO('lifecycle',store.config(),deadline=deadline,cancel=None) as io:
        return await call(io,operation,**payload)


async def reconcile_loop(store):
    """Poll at the existing cadence without importing a new worker each second.

    Each session retains an absolute 45s bound. Failed/expired sessions are
    discarded; cancellation closes and reaps the current worker.
    """
    while True:
        deadline=time.monotonic()+45
        try:
            with BoundedIO('lifecycle',store.config(),deadline=deadline,cancel=None) as io:
                while time.monotonic()<deadline-6:
                    await call(io,'reconcile')
                    await asyncio.sleep(1)
        except (psycopg.Error,RuntimeError,TimeoutError):
            logging.getLogger(__name__).error('Lease reconciliation unavailable')
            await asyncio.sleep(1)


async def heartbeat_loop(io, ctx, token, cancel, *, last_alive):
    while not cancel.is_set():
        await asyncio.sleep(3)
        try:
            alive=await call(io,'heartbeat',c=ctx,token=token)
        except (psycopg.Error,RuntimeError,TimeoutError) as exc:
            logging.getLogger(__name__).warning('Heartbeat session failed: %s',type(exc).__name__)
            cancel.set()
            return
        if alive is None:
            # A terminal operation may briefly lock the producer control row.
            # A bounded lock timeout is inconclusive until the 15s lease ends.
            logging.getLogger(__name__).warning('Heartbeat check delayed by a bounded row lock')
            if time.monotonic()-last_alive<12:
                continue
            alive=False
        if not alive:
            cancel.set()
            return
        last_alive=time.monotonic()


async def produce(store, runtime, admission, cancel, *, _io=None, _deadline=None, _fault=None):
    a = admission
    run, ctx, widgets = a['run_id'], a['context'], []
    deadline = _deadline if _deadline is not None else time.monotonic()+max(
        0, (datetime.fromisoformat(a['deadline_at'])-datetime.now(UTC)).total_seconds())
    io = _io or BoundedIO('lifecycle', store.config(), deadline=deadline, cancel=cancel)
    age=max(0,(datetime.now(UTC)-datetime.fromisoformat(a['heartbeat_at'])).total_seconds())
    beat = asyncio.create_task(heartbeat_loop(io,ctx,a['lease_token'],cancel,last_alive=time.monotonic()-age))
    end = None
    try:
        async with asyncio.timeout_at(deadline-1):
            async with aclosing(runtime(ctx['workspace_id'], ctx['conversation_id'], a['request'],
                                       context=ctx, cancel=cancel, deadline=deadline)) as stream:
                async for event in stream:
                    if cancel.is_set():
                        break
                    if event['type']=='data-run':
                        end=event
                        break
                    await call(io, 'append', c=ctx, event=event)
                    if event['type']=='data-widget':
                        widgets.append(event['data']['widget_id'])
                        if _fault:
                            _fault()
                    delay=int(os.environ.get('RAIL_SCRIPTED_DELAY_MS','0'))/1000
                    if delay:
                        await asyncio.sleep(delay)
    except asyncio.CancelledError:
        cancel.set()
        raise
    except Exception:
        end=terminal(run, 'partial' if widgets else 'failed',
                     'CANCELLED' if cancel.is_set() else 'TIMEOUT' if time.monotonic()>=deadline-1 else 'HOST_FAILED')
    finally:
        beat.cancel()
        await asyncio.gather(beat, return_exceptions=True)
        if end is None and cancel.is_set() and _io is None:
            io.close()
    end=end or terminal(run, 'cancelled' if cancel.is_set() else 'failed',
                        'CANCELLED' if cancel.is_set() else 'RUNTIME_ENDED')
    if widgets:
        end['data']['widget_ids']=list(dict.fromkeys(widgets))
    try:
        if cancel.is_set() or io.process is None:
            io.close()
            # Cancellation fences work immediately; terminal bookkeeping may use
            # only the remainder of the original deadline.
            with BoundedIO('lifecycle', store.config(), deadline=deadline, cancel=None) as closer:
                await call(closer, 'finish', c=ctx, event=end)
        else:
            await call(io, 'finish', c=ctx, event=end)
    except Exception:
        logging.getLogger(__name__).error('Run finalization deferred to lease reconciliation')
    finally:
        if _io is None:
            io.close()
