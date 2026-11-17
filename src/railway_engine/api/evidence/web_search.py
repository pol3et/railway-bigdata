"""Server-authored query and identity; the browser supplies only durable IDs."""
import asyncio
from datetime import UTC,datetime,timedelta
import os
from uuid import UUID

from fastapi import Request
from fastapi.responses import JSONResponse
import httpx

from railway_engine.calculations.contracts import validator
from railway_engine.tools.workspace.http import _strict_json
from railway_engine.tools.web.http import failure,PROTOCOL_VERSION


async def transport(query,admission):
    body=dict(jsonrpc='2.0',id=admission['client_request_id'],method='tools/call',params=dict(name='web_search',arguments=query,_meta={'railway/context':admission}))
    async with httpx.AsyncClient(timeout=25,trust_env=False,follow_redirects=False) as client:
        response=await client.post(os.environ.get('RAIL_WEB_SEARCH_URL','http://rail-web:8003')+'/mcp',json=body,
            headers={'mcp-protocol-version':PROTOCOL_VERSION,'accept':'application/json, text/event-stream'})
        data=response.json()
        if 'error' in data:
            error=data['error'];raise WebFailure(error['data']['code'],error['message'],response.status_code)
        result=data['result']['structuredContent']
        validator('schema/web-search.schema.json').validate(result)
        return result


async def availability():
    try:
        async with httpx.AsyncClient(timeout=3,trust_env=False,follow_redirects=False) as client:
            r=await client.get(os.environ.get('RAIL_WEB_SEARCH_URL','http://rail-web:8003')+'/health')
            return r.json()['availability'] if r.status_code==200 else 'unavailable'
    except Exception:return 'unavailable'


class WebFailure(Exception):
    def __init__(self,code,message,status):self.code,self.message,self.status=code,message,status


def register_web_search_routes(app,store,origin,*,transport=transport,availability=availability):
    def error(exc):
        if isinstance(exc,WebFailure):code,message,status=exc.code,exc.message,exc.status
        elif isinstance(exc,httpx.HTTPError):code,message,status='UNAVAILABLE','Web search unavailable.',503
        else:code,message,status=failure(exc)
        return JSONResponse(dict(error=dict(code=code,message=message,retryable=False)),status_code=status)
    async def body(request,name):
        if request.headers.get('origin')!=origin:raise WebFailure('ORIGIN_DENIED','Request origin denied.',403)
        raw=bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw)>8192:raise ValueError('Body limit')
        p=_strict_json(raw)
        validator('schema/web-search.schema.json#/$defs/'+name).validate(p)
        for k,v in p.items():
            if k.endswith('_id') and str(UUID(v))!=v:raise ValueError('Noncanonical ID')
        return p
    @app.post('/api/web-search')
    async def search(request:Request):
        try:
            p=await body(request,'SearchRequest')
            view=await asyncio.to_thread(store.web_read,{k:p[k] for k in ('conversation_id','report_id','offer_id')})
            if view['offer']['offer_version']!=p['offer_version']:raise WebFailure('STALE_VERSION','This answer has changed.',409)
            admission=store.scope|p|dict(deadline_at=(datetime.now(UTC)+timedelta(seconds=20)).isoformat())
            return JSONResponse(await transport(view['offer']['query'],admission),headers={'Cache-Control':'private, no-store'})
        except Exception as exc:return error(exc)
    @app.get('/api/web-search/offers/{offer_id}')
    async def read(offer_id:str,request:Request):
        try:
            pairs=list(request.query_params.multi_items())
            if len(pairs)!=2 or {k for k,v in pairs}!={'conversation_id','report_id'}:raise ValueError('Query')
            p=dict(pairs,offer_id=offer_id)
            for v in p.values():
                if str(UUID(v))!=v:raise ValueError('ID')
            result=await asyncio.to_thread(store.web_read,p)
            state=await availability()
            if state!='available':result['availability']=state
            return JSONResponse(result,headers={'Cache-Control':'private, no-store'})
        except Exception as exc:return error(exc)
    @app.post('/api/web-search/keep')
    async def keep(request:Request):
        try:return JSONResponse(await asyncio.to_thread(store.web_keep,await body(request,'KeepRequest')),headers={'Cache-Control':'private, no-store'})
        except Exception as exc:return error(exc)
