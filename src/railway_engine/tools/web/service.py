"""One consented provider per reservation. Replays never dispatch."""
import asyncio
from datetime import UTC,datetime
import time

from railway_engine.calculations.contracts import validator
from .provider import validate_query


class WebSearch:
    def __init__(self,ledger,provider):
        from .skill import host_run
        self.ledger,self.provider=ledger,provider
        self.skill_run=host_run()

    async def search(self,query,admission,cancel):
        validate_query(query)
        validator('schema/web-search.schema.json#/$defs/SearchAdmission').validate(admission)
        remaining=(datetime.fromisoformat(admission['deadline_at'].replace('Z','+00:00'))-datetime.now(UTC)).total_seconds()
        deadline=time.monotonic()+min(self.skill_run.limits['deadline_s'],max(0,remaining))
        row=await asyncio.to_thread(self.ledger.reserve,admission)
        dispatch=row.pop('dispatch');stored=row.pop('query',None)
        provider_name=row.pop('provider',None);provider_config=row.pop('provider_config',None)
        if not dispatch:return self.skill_run.validator(row)
        free=row['usage']['reserved_credits']==0
        # SQL alone owns live request/credit ceilings. Bind execution settings
        # here so an old service cannot change the provider or retry policy.
        execution_keys=('call_credits','timeout_s','backoff_s','max_attempts')
        settings=getattr(self.provider,'settings',{})
        start=time.monotonic()
        payload=dict(attempt_id=row['attempt_id'],status='provider_error',leads=[],reported_credits=0 if free else None,
            latency_ms=0,provider_result_count=None,rejected_count=0,provider_request_id=None,
            error=dict(code='UNAVAILABLE',message='Web search provider unavailable.',retryable=False))
        try:
            if (stored!=query or provider_name!=getattr(self.provider,'name',None)
                    or not isinstance(provider_config,dict)
                    or any(provider_config.get(k)!=settings.get(k) for k in execution_keys)):
                payload.update(status='blocked',reported_credits=0,error=dict(code='REQUEST_CONFLICT',message='The search offer has changed.',retryable=False))
            elif cancel.is_set():
                payload.update(status='cancelled',reported_credits=0,error=dict(code='CANCELLED',message='Search cancelled.',retryable=False))
            elif not self.provider.available:
                payload.update(status='blocked',reported_credits=0,error=dict(code='KEY_MISSING',message='Web search is not configured.',retryable=False))
            else:
                task=asyncio.create_task(self.provider.search(stored,deadline=deadline));stop=asyncio.create_task(cancel.wait())
                try:
                    done,_=await asyncio.wait((task,stop),timeout=max(0,deadline-time.monotonic()),return_when=asyncio.FIRST_COMPLETED)
                    if cancel.is_set():raise asyncio.CancelledError()
                    if task not in done:raise TimeoutError()
                    result=task.result()
                    status=('usage_unknown' if result['reported_credits'] is None else 'partial' if result['rejected_count'] else 'ok' if result['leads'] else 'empty')
                    payload.update(result,status=status,error=None)
                finally:
                    for pending in (task,stop):
                        if not pending.done():pending.cancel()
                    await asyncio.gather(task,stop,return_exceptions=True)
        except asyncio.CancelledError:
            payload.update(status='cancelled',error=dict(code='CANCELLED',message='Search cancelled.' if free else 'Search cancelled; its charge may still apply.',retryable=False))
        except TimeoutError:
            payload.update(status='timeout',error=dict(code='TIMEOUT',message='Search timed out.' if free else 'Search timed out; its charge may still apply.',retryable=False))
        except Exception:pass  # never retain provider body, exception text or credentials
        payload['latency_ms']=int((time.monotonic()-start)*1000)
        receipt=await asyncio.shield(asyncio.to_thread(self.ledger.settle,admission,payload))
        return self.skill_run.validator(receipt)
