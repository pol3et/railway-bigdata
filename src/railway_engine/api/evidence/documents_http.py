"""Saved document page and lineage routes with scoped canonical targets."""
import asyncio
import re
from fastapi import Request
from fastapi.responses import JSONResponse,Response
from .documents import MAX_IMAGE,validate_target
from .statistics import SourceError

HEADERS={'Cache-Control':'private, no-store','X-Content-Type-Options':'nosniff'}


def register_document_routes(app,viewer):
    @app.get('/api/lineage/{cell_key}')
    async def lineage(cell_key:str,request:Request):
        try:
            pairs=list(request.query_params.multi_items());q=dict(pairs)
            if len(pairs)!=len(q) or set(q)!={'run_id','evidence_id','passage_id','read_handle','start','end'}:raise SourceError('INVALID_REQUEST',400)
            if any(not re.fullmatch('0|[1-9][0-9]{0,9}',q[k]) for k in ('start','end')):raise SourceError('INVALID_REQUEST',400)
            t=q|dict(start=int(q['start']),end=int(q['end']));validate_target(t)
            if cell_key!=f"{t['passage_id']}:{t['start']}:{t['end']}":raise SourceError('INVALID_REQUEST',400)
            resolved=await viewer.resolve(t,asyncio.get_running_loop().time()+5)
            return JSONResponse(dict(target=t,manifest_handle=resolved['manifest_handle'],window=resolved['window'],
                original_sha=resolved['resolution']['artifact_sha'],page_images=[a['sha256'] for a in resolved['artifacts'] if a['media_type']=='image/png']),headers=HEADERS)
        except SourceError as exc:return JSONResponse(dict(code=exc.code),status_code=exc.status,headers=HEADERS)

    @app.get('/api/artifacts/{sha}/pages/{page}')
    async def image(sha:str,page:str,request:Request):
        cancel=asyncio.Event();watcher=None
        async def disconnected():
            while not cancel.is_set():
                if await request.is_disconnected(): cancel.set();return
                await asyncio.sleep(.025)
        try:
            pairs=list(request.query_params.multi_items());q=dict(pairs)
            if len(pairs)!=len(q) or set(q)!={'size','evidence','run_id','passage_id','read_handle','start','end'} or q['size']!='view':
                raise SourceError('INVALID_REQUEST',400)
            if not re.fullmatch('[0-9a-f]{64}',sha) or not re.fullmatch('[1-9][0-9]{0,8}',page): raise SourceError('INVALID_REQUEST',400)
            if any(not re.fullmatch('0|[1-9][0-9]{0,9}',q[k]) for k in ('start','end')): raise SourceError('INVALID_REQUEST',400)
            target=dict(evidence_id=q['evidence'],**{k:q[k] for k in ('run_id','passage_id','read_handle')},start=int(q['start']),end=int(q['end']))
            validate_target(target)
            watcher=asyncio.create_task(disconnected())
            async with asyncio.timeout(5):
                data=await viewer.page(target,sha,int(page),deadline=asyncio.get_running_loop().time()+5,cancel=cancel)
            if not isinstance(data,bytes) or len(data)>MAX_IMAGE: raise SourceError('TOO_LARGE',413)
            return Response(data,media_type='image/png',headers=HEADERS)
        except TimeoutError: return JSONResponse(dict(code='TIMEOUT'),status_code=504,headers=HEADERS)
        except SourceError as exc: return JSONResponse(dict(code=exc.code),status_code=exc.status,headers=HEADERS)
        except Exception: return JSONResponse(dict(code='STORAGE_UNAVAILABLE'),status_code=503,headers=HEADERS)
        finally:
            cancel.set()
            if watcher: watcher.cancel();await asyncio.gather(watcher,return_exceptions=True)
