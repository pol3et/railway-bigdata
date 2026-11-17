"""A label-free request through the genuine runtime, with terminal audit capture."""
import asyncio
from copy import deepcopy
from dataclasses import asdict
import inspect
import time
from uuid import uuid4

from .bank import digest
from .fixtures import materialise
from .ledger import reconcile
from .observations import from_record
from .runner import Observation


class RuntimeArm:
    def __init__(self,store,*,entrypoint=None,model_options=None,name='scripted-runtime'):
        if entrypoint is None:
            from railway_engine.runtime.loop.service import run_turn
            entrypoint=run_turn
        self.store,self.entrypoint,self.model_options=store,entrypoint,model_options
        self.name=name;self.unresolved=False

    def evaluate(self,request):
        return asyncio.run(self.evaluate_async(request))

    async def evaluate_async(self,request,*,cancel=None,deadline=None):
        if self.unresolved:raise ValueError('unresolved ledger receipts; reconcile before dispatch')
        cancel=cancel or asyncio.Event()
        deadline=min(deadline or float('inf'),time.monotonic()+45)
        started=time.monotonic();events=[];records=[];prepared=None;error=None;observed=Observation()
        run_id=str(uuid4())
        claim=self.store.claim(request,digest(asdict(request)),run_id)
        if not claim['admitted']:raise ValueError('agentic trial already claimed; replay saved evidence')
        lease_errors=[];duplicate_record=False
        async def heartbeat():
            while True:
                await asyncio.sleep(3)
                try:await asyncio.to_thread(self.store.heartbeat)
                except Exception as exc:
                    lease_errors.append(type(exc).__name__);cancel.set();return
        pulse=asyncio.create_task(heartbeat()) if hasattr(self.store,'heartbeat') else None
        def sink(record):
            nonlocal duplicate_record
            if records:
                duplicate_record=True
                raise ValueError('duplicate terminal observation')
            records.append(deepcopy(record))
        try:
            async with asyncio.timeout_at(deadline):
                prepared=await materialise(request,trial_id=claim['run_id'],variant=request.variant,store=self.store)
                kwargs=dict(context=prepared.context,cancel=cancel,deadline=deadline)
                if self.model_options is not None:kwargs['model_options']=self.model_options
                # Older entrypoints produce no record. That is unmeasured, never
                # inferred from an answer or model output.
                if 'observation_sink' in inspect.signature(self.entrypoint).parameters:kwargs['observation_sink']=sink
                async for event in self.entrypoint(prepared.context['workspace_id'],prepared.context['conversation_id'],prepared.request,**kwargs):
                    events.append(deepcopy(event))
                    if hasattr(self.store,'append'):self.store.append(prepared,event)
            if not records:error='observation_unavailable'
            terminal=next((event['data'] for event in reversed(events) if event['type']=='data-run'),{})
            if terminal.get('status') in ('failed','cancelled') or (
                    terminal.get('status')=='partial' and terminal.get('finish_reason')=='TIMEOUT'):
                error=terminal.get('finish_reason') or terminal['status']
            if lease_errors:error=lease_errors[0]
        except asyncio.CancelledError:
            cancel.set();error='cancelled'
            raise
        except TimeoutError:
            cancel.set();error='timed_out'
        except Exception as exc:
            error=type(exc).__name__
        finally:
            if pulse is not None:
                pulse.cancel();await asyncio.gather(pulse,return_exceptions=True)
            if prepared is not None and records and not duplicate_record:
                try:observed=from_record(records[0],agent_run_id=prepared.context['agent_run_id'])
                except Exception as exc:error=error or type(exc).__name__
            observed.error=error
            observed.wall_ms=round((time.monotonic()-started)*1000)
            if prepared is not None:
                observed.fixture_sha256=prepared.fixture_sha256;observed.snapshot_sha256=prepared.snapshot_sha256
                observed.setup_run_ids=list(prepared.setup_run_ids)
                try:
                    self.store.finish(prepared,events,error)
                except Exception as exc:
                    observed.error=observed.error or type(exc).__name__
                try:
                    snapshot=self.store.receipts(prepared.context)
                    observed.ledger,observed.ledger_complete=reconcile(snapshot,observed.turn['model_calls'] if observed.turn else None)
                    if hasattr(self.store,'setup_receipts'):observed.setup_ledger=self.store.setup_receipts(prepared)
                except Exception as exc:
                    observed.ledger_complete=False
                    observed.error=observed.error or type(exc).__name__
            else:
                observed.ledger_complete=False
                if hasattr(self.store,'preparation_receipts'):
                    try:
                        observed.setup_run_ids,observed.setup_ledger=self.store.preparation_receipts(claim['run_id'])
                    except Exception as exc:observed.error=observed.error or type(exc).__name__
            self.unresolved=not observed.ledger_complete or any(r['settled_micro_usd'] is None
                or r['latency_ms'] is None or not r.get('usage_known',True) for r in observed.setup_ledger)
            self.store.persist(request,observed,events)
        return observed
