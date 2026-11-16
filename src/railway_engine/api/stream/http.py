"""Same-origin chat admission, durable SSE tails and pinned result reads."""
import asyncio
from contextlib import asynccontextmanager, aclosing
from datetime import UTC, datetime
import json
import logging
import os
import traceback
from uuid import UUID
import psycopg
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse
from railway_engine.calculations.contracts import validator
from .projection import frame, sse
from .runtime_adapter import select_runtime, RuntimeUnavailable

MAX_BODY=128*1024

def validate_request(body):
    try:
        validator('schema/stream.schema.json#/$defs/ChatRequest').validate(body)
        if not body['message']['text'].strip(): raise ValueError('Empty message')
        if len(body['message']['text'])>20000: raise ValueError('Message too long')
    except Exception as exc:
        raise ValueError('INVALID_REQUEST') from exc
    return body


def terminal(run,status,reason):
    return dict(seq=1,part_id='r:'+run,type='data-run',data=dict(status=status,finish_reason=reason,
        widget_ids=[],latency_ms=0,first_widget_ms=None,spend_micros=None,budget='reserved'))

class Supervisor:
    def __init__(self,store,runtime): self.store,self.runtime=store,runtime; self.tasks={}; self.signals={}; self.faulted=False
    def start(self,admission):
        run=admission['run_id']
        if admission['replayed'] or run in self.tasks: return
        cancel=asyncio.Event(); self.signals[run]=cancel
        task=asyncio.create_task(self.produce(admission,cancel)); self.tasks[run]=task
        task.add_done_callback(lambda _: (self.tasks.pop(run,None),self.signals.pop(run,None)))
    async def produce(self,a,cancel):
        run=a['run_id']; ctx=a['context']; widgets=[]
        deadline=asyncio.get_running_loop().time()+max(0,(datetime.fromisoformat(a['deadline_at'])-datetime.now(UTC)).total_seconds())
        async def heartbeat():
            while True:
                await asyncio.sleep(3)
                if not await asyncio.to_thread(self.store.heartbeat,ctx,a['lease_token']): cancel.set(); return
        beat=asyncio.create_task(heartbeat())
        end=None
        try:
            async with asyncio.timeout_at(deadline-1):
                async with aclosing(self.runtime(ctx['workspace_id'],ctx['conversation_id'],a['request'],context=ctx,cancel=cancel,deadline=deadline)) as stream:
                    async for event in stream:
                        if cancel.is_set(): break
                        if event['type']=='data-run': end=event; break
                        await asyncio.to_thread(self.store.append,ctx,event)
                        if event['type']=='data-widget':
                            widgets.append(event['data']['widget_id'])
                            if os.environ.get('RAIL_SCRIPTED_FAULT')=='once-after-widget' and not self.faulted:
                                self.faulted=True; raise RuntimeError('Injected failure')
                        delay=int(os.environ.get('RAIL_SCRIPTED_DELAY_MS','0'))/1000
                        if delay: await asyncio.sleep(delay)
        except asyncio.CancelledError:
            cancel.set(); raise  # Process shutdown is reconciled by the persisted lease.
        except Exception as exc:
            frames=traceback.extract_tb(exc.__traceback__)
            logging.getLogger(__name__).error('Producer failed: %s at %s',type(exc).__name__,
                [(f.name,f.lineno) for f in frames])
            end=terminal(run,'partial' if widgets else 'failed','TIMEOUT' if asyncio.get_running_loop().time()>=deadline-1 else 'HOST_FAILED')
        finally:
            beat.cancel(); await asyncio.gather(beat,return_exceptions=True)
        end=end or terminal(run,'cancelled' if cancel.is_set() else 'failed','CANCELLED' if cancel.is_set() else 'RUNTIME_ENDED')
        if widgets: end['data']['widget_ids']=widgets
        try: await asyncio.to_thread(self.store.finish,ctx,end)
        except psycopg.Error: logging.getLogger(__name__).error('Run finalization deferred to lease reconciliation')
    async def shutdown(self):
        for task in list(self.tasks.values()): task.cancel()
        await asyncio.gather(*list(self.tasks.values()),return_exceptions=True)


def create_app(store, runtime=None, origin=None):
    origin=origin or os.environ.get('RAIL_PUBLIC_ORIGIN','http://localhost:3457')
    supervisor=Supervisor(store,runtime)
    async def reconcile():
        while True:
            try: await asyncio.to_thread(store.reconcile)
            except psycopg.Error: logging.getLogger(__name__).error('Lease reconciliation unavailable')
            await asyncio.sleep(1)
    @asynccontextmanager
    async def lifespan(app):
        await asyncio.to_thread(store.reconcile)
        task=asyncio.create_task(reconcile())
        yield
        task.cancel(); await asyncio.gather(task,return_exceptions=True); await supervisor.shutdown()
    app=FastAPI(lifespan=lifespan); app.state.supervisor=supervisor
    @app.middleware('http')
    async def boundary(request,call_next):
        if request.method in {'POST','PUT'} and request.headers.get('origin')!=origin:
            return JSONResponse({'code':'ORIGIN_DENIED'},status_code=403)
        try: return await call_next(request)
        except RuntimeUnavailable: return JSONResponse({'code':'RUNTIME_NOT_INSTALLED'},status_code=503)
        except psycopg.errors.SerializationFailure: return JSONResponse({'code':'CONFLICT'},status_code=409)
        except psycopg.errors.InsufficientPrivilege: return JSONResponse({'code':'UNAVAILABLE'},status_code=404)
        except (ValueError,psycopg.errors.InvalidParameterValue): return JSONResponse({'code':'INVALID_REQUEST'},status_code=400)
        except psycopg.Error: return JSONResponse({'code':'STORAGE_UNAVAILABLE'},status_code=503)
    async def body(request):
        data=bytearray()
        async for chunk in request.stream():
            data.extend(chunk)
            if len(data)>MAX_BODY: raise ValueError('Body too large')
        return json.loads(data)
    async def tail(run,after):
        yield frame(dict(type='start',messageId=run,messageMetadata={'runId':run}))
        while True:
            result=await asyncio.to_thread(store.read,run,after)
            for entry in result['events']:
                yield sse(entry['event']); after=entry['seq']
            if not result['active']:
                yield frame({'type':'finish'}); yield 'data: [DONE]\n\n'; return
            await asyncio.sleep(.25)
    def response(run,after=0):
        return StreamingResponse(tail(run,after),media_type='text/event-stream',headers={
            'x-vercel-ai-ui-message-stream':'v1','Cache-Control':'no-cache, no-transform','X-Accel-Buffering':'no','X-Run-ID':run})
    @app.get('/health')
    async def health():
        from railway_engine.models.composition import selected_profile_name, resolve_profile
        try:
            if selected_profile_name()!='scripted':
                from pathlib import Path
                resolve_profile(record=json.loads(Path(os.environ['RAIL_MODEL_QUALIFICATION']).read_text()))
        except Exception:
            return JSONResponse({'ok':False,'code':'MODEL_UNQUALIFIED'},status_code=503)
        return {'ok':True}
    @app.get('/api/configuration')
    async def configuration():
        from railway_engine.models.composition import profile_display
        return profile_display()
    @app.post('/api/conversations')
    async def bootstrap(request:Request): return await asyncio.to_thread(store.bootstrap,await body(request))
    @app.get('/api/reports/{report}')
    async def snapshot(report:str):
        UUID(report); return await asyncio.to_thread(store.snapshot,report)
    @app.post('/api/chat')
    async def chat(request:Request):
        req=validate_request(await body(request))
        supervisor.runtime=runtime or select_runtime(os.environ.get('RAIL_RUNTIME','engine'))
        a=await asyncio.to_thread(store.admit,req)
        supervisor.start(a)
        return response(a['run_id'])
    def widget_response(result):
        if result['ok']: return JSONResponse(result)
        status={'STALE_VERSION':409,'DEPENDENT_ITEMS':409,'SCOPE_MISMATCH':403,'INVALID_ARGUMENT':400,'TIMEOUT':504}.get(result['error']['code'],422)
        return JSONResponse(result,status_code=status)
    async def widget_action(widget_id,request,undo=False):
        from .widget_actions import failure
        from jsonschema import ValidationError
        UUID(widget_id)
        raw=bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw)>MAX_BODY: return JSONResponse(failure('INVALID_ARGUMENT','Request exceeds 128 KiB.'),status_code=413)
        try:
            req=json.loads(raw)
            validator('schema/widget-interaction.schema.json#/$defs/'+('UndoRequest' if undo else 'EditRequest')).validate(req)
            result=await asyncio.to_thread(store.widget_action,widget_id,req,undo)
            return widget_response(result)
        except (ValueError,ValidationError):
            return JSONResponse(failure('INVALID_ARGUMENT','Malformed widget action.'),status_code=400)
        except (psycopg.errors.QueryCanceled,psycopg.errors.LockNotAvailable):
            return JSONResponse(failure('TIMEOUT','The action timed out. Retry with the same request identity.'),status_code=504)
        except psycopg.Error:
            return JSONResponse(failure('INVALID_ARGUMENT','Widget storage is unavailable.'),status_code=503)
    @app.post('/api/widgets/{widget_id}/edits')
    async def edit_widget(widget_id:str,request:Request): return await widget_action(widget_id,request)
    @app.post('/api/widgets/{widget_id}/undo')
    async def undo_widget(widget_id:str,request:Request): return await widget_action(widget_id,request,True)
    @app.get('/api/widgets/{widget_id}')
    async def read_widget(widget_id:str,conversation_id:str,report_id:str,version:int|None=None):
        from .widget_actions import failure
        UUID(widget_id); UUID(conversation_id); UUID(report_id)
        if version is not None and version<1: return JSONResponse(failure('INVALID_ARGUMENT','Invalid version.'),status_code=400)
        try: return widget_response(await asyncio.to_thread(store.widget_read,widget_id,conversation_id,report_id,version))
        except psycopg.errors.InsufficientPrivilege: return JSONResponse(failure('SCOPE_MISMATCH','Widget or report scope refused.'),status_code=403)
    @app.get('/api/runs/{run}/events')
    async def events(run:str,after_seq:int=0):
        UUID(run); await asyncio.to_thread(store.read,run,after_seq)
        return response(run,after_seq)
    @app.post('/api/runs/{run}/cancel')
    async def cancel(run:str,request:Request):
        UUID(run)
        if await body(request)!={}: raise ValueError('Empty object required')
        result=await asyncio.to_thread(store.cancel,run)
        if run in supervisor.signals: supervisor.signals[run].set()
        return result
    @app.get('/api/runs/{run}/display')
    async def display(run:str):
        UUID(run); return await asyncio.to_thread(store.display,run)
    @app.get('/api/evidence/{evidence}')
    async def evidence(evidence:str,run_id:str):
        UUID(evidence); UUID(run_id); return await asyncio.to_thread(store.inspect,run_id,evidence)
    from railway_engine.api.evidence.routes import register_source_routes
    register_source_routes(app,store)
    from railway_engine.api.evidence.reports import ReportService
    from railway_engine.api.evidence.reports_http import create_router
    app.include_router(create_router(ReportService(store),origin))
    return app
