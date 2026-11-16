"""Same-origin chat admission, durable SSE tails and pinned result reads."""
import asyncio
from contextlib import asynccontextmanager, aclosing
from datetime import UTC, datetime
import json
import logging
import os
import time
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


from railway_engine.runtime.lifecycle import terminal, produce, maintenance

class Supervisor:
    def __init__(self,store,runtime): self.store,self.runtime=store,runtime; self.tasks={}; self.signals={}; self.faulted=False
    def start(self,admission):
        run=admission['run_id']
        if admission['replayed'] or run in self.tasks: return
        cancel=asyncio.Event(); self.signals[run]=cancel
        from railway_engine.models.bounded_io import BoundedIO
        deadline=time.monotonic()+max(0,(datetime.fromisoformat(admission['deadline_at'])-datetime.now(UTC)).total_seconds())
        io=BoundedIO('lifecycle',self.store.config(),deadline=deadline,cancel=cancel)
        task=asyncio.create_task(self.produce(admission,cancel,io,deadline)); self.tasks[run]=task
        task.add_done_callback(lambda _: (self.tasks.pop(run,None),self.signals.pop(run,None)))
    async def produce(self,a,cancel,io=None,deadline=None):
        def fault():
            if os.environ.get('RAIL_SCRIPTED_FAULT')=='once-after-widget' and not self.faulted:
                self.faulted=True
                raise RuntimeError('Injected failure')
        try:
            await produce(self.store,self.runtime,a,cancel,_fault=fault,_io=io,_deadline=deadline)
        finally:
            if io is not None: io.close()
    async def shutdown(self):
        for task in list(self.tasks.values()): task.cancel()
        await asyncio.gather(*list(self.tasks.values()),return_exceptions=True)


def create_app(store, runtime=None, origin=None):
    origin=origin or os.environ.get('RAIL_PUBLIC_ORIGIN','http://localhost:3457')
    supervisor=Supervisor(store,runtime)
    async def reconcile():
        while True:
            try: await maintenance(store,'reconcile')
            except (psycopg.Error,RuntimeError,TimeoutError): logging.getLogger(__name__).error('Lease reconciliation unavailable')
            await asyncio.sleep(1)
    @asynccontextmanager
    async def lifespan(app):
        await maintenance(store,'reconcile')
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
        a=await maintenance(store,'admit',deadline=time.monotonic()+45,request=req)
        supervisor.start(a)
        return response(a['run_id'])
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
