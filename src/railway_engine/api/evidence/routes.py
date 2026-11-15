"""Strict same-origin retained-window endpoint; selectors are server resolved."""
import asyncio
import re

from fastapi import Request
from fastapi.responses import JSONResponse
from .statistics import SourceViewer, SourceError, validate_target

HEADERS = {'Cache-Control':'private, no-store'}


def register_source_routes(app, store):
    viewer = SourceViewer(store)

    @app.get('/api/editions/{edition_id}/window')
    async def window(edition_id: str, request: Request):
        cancel = asyncio.Event()
        async def disconnect():
            while not cancel.is_set():
                if await request.is_disconnected(): cancel.set(); return
                await asyncio.sleep(.025)
        watcher = None
        try:
            pairs = list(request.query_params.multi_items())
            allowed = {'cell','run_id','reading_id','fetch_id','rows_before','rows_after'}
            if len(pairs) != len(dict(pairs)) or set(dict(pairs))-allowed:
                raise SourceError('INVALID_REQUEST',400)
            query = dict(pairs)
            if not {'cell','run_id','reading_id','fetch_id'} <= set(query):
                raise SourceError('INVALID_REQUEST',400)
            target = dict(edition_id=edition_id,evidence_id=query['cell'],**{k:query[k] for k in ('run_id','reading_id','fetch_id')})
            validate_target(target,require_hash=False)
            options = {'columns':[]}
            for key in ('rows_before','rows_after'):
                value = query.get(key,'2')
                if not re.fullmatch(r'0|[1-9][0-9]?',value) or int(value)>50:
                    raise SourceError('INVALID_REQUEST',400)
                options[key] = int(value)
            watcher = asyncio.create_task(disconnect())
            result = await viewer.window(target,options,deadline=asyncio.get_running_loop().time()+5,cancel=cancel)
            return JSONResponse(result,headers=HEADERS)
        except SourceError as exc:
            return JSONResponse({'code':exc.code},status_code=exc.status,headers=HEADERS)
        finally:
            if watcher:
                watcher.cancel(); await asyncio.gather(watcher,return_exceptions=True)
