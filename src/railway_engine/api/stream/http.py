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
        if body.get('action') is None:
            if not body['message']['text'].strip(): raise ValueError('Empty message')
            if len(body['message']['text'])>20000: raise ValueError('Message too long')
    except Exception as exc:
        raise ValueError('INVALID_REQUEST') from exc
    return body


from railway_engine.runtime.lifecycle import terminal, produce, maintenance, reconcile_loop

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
    @asynccontextmanager
    async def lifespan(app):
        await maintenance(store,'reconcile')
        task=asyncio.create_task(reconcile_loop(store))
        yield
        task.cancel(); await asyncio.gather(task,return_exceptions=True); await supervisor.shutdown()
    app=FastAPI(lifespan=lifespan); app.state.supervisor=supervisor
    from railway_engine.approvals.http import register as register_approvals
    register_approvals(app, store)
    from railway_engine.api.evidence.web_search import register_web_search_routes
    register_web_search_routes(app,store,origin)
    @app.middleware('http')
    async def boundary(request,call_next):
        if request.method in {'POST','PUT'} and request.headers.get('origin')!=origin:
            if request.url.path.startswith('/api/web-search'):
                response=JSONResponse(dict(error=dict(code='ORIGIN_DENIED',message='Request origin denied.',retryable=False)),status_code=403)
            else:
                response=JSONResponse({'code':'ORIGIN_DENIED'},status_code=403)
        else:
            try: response=await call_next(request)
            except RuntimeUnavailable: response=JSONResponse({'code':'RUNTIME_NOT_INSTALLED'},status_code=503)
            except psycopg.errors.SerializationFailure: response=JSONResponse({'code':'CONFLICT'},status_code=409)
            except psycopg.errors.InsufficientPrivilege: response=JSONResponse({'code':'UNAVAILABLE'},status_code=404)
            except (ValueError,psycopg.errors.InvalidParameterValue): response=JSONResponse({'code':'INVALID_REQUEST'},status_code=400)
            except psycopg.Error: response=JSONResponse({'code':'STORAGE_UNAVAILABLE'},status_code=503)
        if request.url.path=='/api/fetch' or request.url.path.startswith('/api/fetch/'):
            response.headers['Cache-Control']='private, no-store'
        return response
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
    @app.get('/api/capabilities')
    async def capabilities():
        return await asyncio.to_thread(store.capabilities)
    @app.post('/api/conversations')
    async def bootstrap(request:Request): return await asyncio.to_thread(store.bootstrap,await body(request))
    @app.get('/api/reports/{report}')
    async def snapshot(report:str):
        UUID(report); return await asyncio.to_thread(store.snapshot,report)
    @app.get('/api/runs/{run}/details')
    async def details(run:str):
        UUID(run)
        return JSONResponse(await asyncio.to_thread(store.details,run),headers={'Cache-Control':'private, no-store'})
    @app.post('/api/chat')
    async def chat(request:Request):
        raw=await body(request)
        try: req=validate_request(raw)
        except ValueError:
            if isinstance(raw,dict) and raw.get('action') is not None:
                from .ask_store import PatchError
                return JSONResponse(PatchError('INVALID_ARGUMENT').result(),status_code=400)
            raise
        if req.get('action') is None:
            supervisor.runtime=runtime or select_runtime(os.environ.get('RAIL_RUNTIME','engine'))
        try: a=await maintenance(store,'admit',deadline=time.monotonic()+45,request=req)
        except (TimeoutError,RuntimeError,psycopg.Error) as exc:
            if req.get('action') is None: raise
            from .ask_store import PatchError, error
            failure=PatchError('STORAGE_UNAVAILABLE') if isinstance(exc,RuntimeError) else error(exc)
            return JSONResponse(failure.result(),status_code=failure.status)
        if req.get('action') is not None:
            from .ask_store import ERRORS
            if 'error' in a: return JSONResponse(a,status_code=ERRORS[a['error']['code']][0])
            supervisor.runtime=runtime or select_runtime(os.environ.get('RAIL_RUNTIME','engine'))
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
    from railway_engine.api.evidence.documents import DocumentViewer
    from railway_engine.api.evidence.documents_http import register_document_routes
    register_document_routes(app,DocumentViewer(store))
    from railway_engine.api.evidence.fetch_http import register_fetch_routes
    register_fetch_routes(app,store,origin)
    from railway_engine.api.evidence.reports import ReportService
    from railway_engine.api.evidence.reports_http import create_router
    app.include_router(create_router(ReportService(store),origin))
    return app
