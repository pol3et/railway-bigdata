"""Explicit user acquisition of held link IDs through the existing fetch service."""
import asyncio
import json
from uuid import UUID
import psycopg
from fastapi import Request
from fastapi.responses import JSONResponse


def canonical(value):
    if not isinstance(value,str) or str(UUID(value))!=value: raise ValueError('Noncanonical ID')
    return value


def register_fetch_routes(app,store,origin):
    @app.post('/api/fetch')
    async def request_fetch(request:Request):
        if request.headers.get('origin')!=origin:
            return JSONResponse(dict(code='ORIGIN_DENIED'),status_code=403)
        try:
            raw=bytearray()
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw)>8192: raise ValueError('Body limit')
            from railway_engine.tools.workspace.http import _strict_json
            p=_strict_json(raw)
            if not isinstance(p,dict) or set(p)!={'conversation_id','request_id','link_id','purpose','page_hint','reason'}: raise ValueError('Fields')
            for key in ('conversation_id','request_id','link_id'):canonical(p[key])
            if p['purpose'] not in ('read_page','store_document'):raise ValueError('Purpose')
            if p['page_hint'] is not None and (type(p['page_hint']) is not int or not 1<=p['page_hint']<=10000):raise ValueError('Page')
            if p['reason'] is not None and (not isinstance(p['reason'],str) or len(p['reason'])>500):raise ValueError('Reason')
            result=await asyncio.to_thread(store.fetch_request,p)
            return JSONResponse(result,status_code=202 if result['status'] in ('accepted','duplicate') else 422,headers={'Cache-Control':'private, no-store'})
        except (ValueError,TypeError):return JSONResponse(dict(code='INVALID_REQUEST'),status_code=400)
        except psycopg.errors.InsufficientPrivilege:return JSONResponse(dict(code='UNAVAILABLE'),status_code=404)
        except (psycopg.Error,RuntimeError):return JSONResponse(dict(code='FETCH_UNAVAILABLE'),status_code=503)

    @app.get('/api/fetch/{request_id}')
    async def fetch_status(request_id:str,request:Request):
        try:
            pairs=list(request.query_params.multi_items())
            if len(pairs)!=1 or pairs[0][0]!='conversation_id':raise ValueError('Query')
            result=await asyncio.to_thread(store.fetch_status,canonical(request_id),canonical(pairs[0][1]))
            return JSONResponse(result,headers={'Cache-Control':'private, no-store'})
        except (ValueError,TypeError):return JSONResponse(dict(code='INVALID_REQUEST'),status_code=400)
        except psycopg.errors.InsufficientPrivilege:return JSONResponse(dict(code='UNAVAILABLE'),status_code=404)
        except (psycopg.Error,RuntimeError):return JSONResponse(dict(code='FETCH_UNAVAILABLE'),status_code=503)
