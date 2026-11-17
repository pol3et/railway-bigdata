"""Private stateless MCP transport; no browser requests, redirects or retries."""
import asyncio
from contextlib import asynccontextmanager
import json
from pathlib import Path

import psycopg
from fastapi import FastAPI,Request
from fastapi.responses import JSONResponse,Response

from railway_engine.tools.workspace.http import _strict_json

PROTOCOL_VERSION='2025-11-25'


def failure(exc):
    if isinstance(exc,psycopg.errors.InsufficientPrivilege):return 'UNAVAILABLE','Search unavailable.',404
    if isinstance(exc,psycopg.errors.SerializationFailure):return 'REQUEST_CONFLICT','This answer has changed.',409
    if isinstance(exc,psycopg.errors.ProgramLimitExceeded):return 'BUDGET_REACHED','Web search spending limit reached.',409
    if isinstance(exc,psycopg.errors.LockNotAvailable):return 'RUN_ACTIVE','A web search is already running.',409
    if isinstance(exc,(TimeoutError,psycopg.errors.QueryCanceled)):return 'TIMEOUT','Search timed out.',504
    if isinstance(exc,psycopg.Error):return 'STORAGE_UNAVAILABLE','Search storage unavailable.',503
    return 'INVALID_ARGUMENT','Invalid web search request.',400


def create_app(service):
    @asynccontextmanager
    async def lifespan(app):
        yield
        client=getattr(service.provider,'client',None)
        if client is not None:await client.aclose()
    app=FastAPI(lifespan=lifespan,docs_url=None,redoc_url=None,openapi_url=None)
    @app.middleware('http')
    async def private(request,call_next):
        if request.headers.get('origin') is not None:return Response(status_code=403)
        return await call_next(request)
    @app.get('/health')
    async def health():
        try:
            await asyncio.to_thread(service.ledger.health)
            return dict(ok=True,server='rail-web',protocolVersion=PROTOCOL_VERSION,
                availability='available' if service.provider.available else 'key_missing')
        except Exception:return JSONResponse(dict(ok=False,server='rail-web'),status_code=503)
    @app.post('/mcp')
    async def mcp(request:Request):
        rid=None
        try:
            raw=bytearray()
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw)>8192:return Response(status_code=413)
            body=_strict_json(raw)
            if not isinstance(body,dict) or body.get('jsonrpc')!='2.0':raise ValueError('Envelope')
            rid=body.get('id')
            if rid is None and body.get('method')=='notifications/initialized':return Response(status_code=202)
            if not isinstance(rid,(str,int)):raise ValueError('Envelope')
            if body.get('method')=='initialize':
                return dict(jsonrpc='2.0',id=rid,result=dict(protocolVersion=PROTOCOL_VERSION,capabilities=dict(tools={}),serverInfo=dict(name='rail-web',version='1')))
            if request.headers.get('mcp-protocol-version',PROTOCOL_VERSION)!=PROTOCOL_VERSION:raise ValueError('Protocol')
            if body.get('method')=='tools/list':
                schema=json.loads((Path(__file__).resolve().parents[4]/'contracts/tools/web_search.model.schema.json').read_text())
                return dict(jsonrpc='2.0',id=rid,result=dict(tools=[dict(name='web_search',description='Search a saved, user-authorized offer for untrusted web leads.',
                    inputSchema={k:v for k,v in schema.items() if k not in ('$schema','$id','title')})]))
            params=body['params']
            if body.get('method')!='tools/call' or set(params)!={'name','arguments','_meta'} or params['name']!='web_search':raise ValueError('Tool')
            if set(params['_meta'])!={'railway/context'}:raise ValueError('Host metadata')
            result=await service.search(params['arguments'],params['_meta']['railway/context'],asyncio.Event())
            return dict(jsonrpc='2.0',id=rid,result=dict(content=[],structuredContent=result,isError=False))
        except Exception as exc:
            code,message,status=failure(exc)
            return JSONResponse(dict(jsonrpc='2.0',id=rid,error=dict(code=-32602,message=message,data=dict(code=code,retryable=False))),status_code=status)
    return app
