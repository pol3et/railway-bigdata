"""Explicit user acquisition of held link IDs through the existing fetch service."""
import asyncio
from uuid import UUID
import psycopg
from fastapi import Request
from fastapi.responses import JSONResponse

PRIVATE = {'Cache-Control': 'private, no-store'}


def response(value, status=200):
    return JSONResponse(value, status_code=status, headers=PRIVATE)


def error(code, status):
    return response(dict(code=code), status)


def canonical(value):
    if not isinstance(value,str) or str(UUID(value))!=value: raise ValueError('Noncanonical ID')
    return value


def register_fetch_routes(app,store,origin):
    @app.post('/api/fetch')
    async def request_fetch(request:Request):
        if request.headers.get('origin')!=origin:
            return error('ORIGIN_DENIED', 403)
        try:
            raw=bytearray()
            async for chunk in request.stream():
                raw.extend(chunk)
                if len(raw)>8192: return error('TOO_LARGE', 413)
            from railway_engine.tools.workspace.http import _strict_json
            p=_strict_json(raw)
            if not isinstance(p,dict) or set(p)!={'conversation_id','request_id','offer_id'}: raise ValueError('Fields')
            for key in p: canonical(p[key])
            result=await asyncio.to_thread(store.fetch_request,p)
            return response(result, 422 if result['status']['state']=='failed' and not result['duplicate'] else 202)
        except (ValueError,TypeError):return error('INVALID_REQUEST',400)
        except psycopg.errors.InsufficientPrivilege:return error('UNAVAILABLE',404)
        except psycopg.errors.SerializationFailure:return error('REQUEST_CONFLICT',409)
        except (psycopg.Error,RuntimeError):return error('FETCH_UNAVAILABLE',503)

    @app.get('/api/fetch/offers/{offer_id}')
    async def offer_status(offer_id:str,request:Request):
        try:
            pairs=list(request.query_params.multi_items())
            if len(pairs)!=1 or pairs[0][0]!='conversation_id':raise ValueError('Query')
            result=await asyncio.to_thread(store.fetch_by_offer,canonical(offer_id),canonical(pairs[0][1]))
            return response(dict(status=result))
        except (ValueError,TypeError):return error('INVALID_REQUEST',400)
        except psycopg.errors.InsufficientPrivilege:return error('UNAVAILABLE',404)
        except (psycopg.Error,RuntimeError):return error('FETCH_UNAVAILABLE',503)

    @app.get('/api/fetch/{request_id}')
    async def fetch_status(request_id:str,request:Request):
        try:
            pairs=list(request.query_params.multi_items())
            if len(pairs)!=1 or pairs[0][0]!='conversation_id':raise ValueError('Query')
            result=await asyncio.to_thread(store.fetch_status,canonical(request_id),canonical(pairs[0][1]))
            return response(result)
        except (ValueError,TypeError):return error('INVALID_REQUEST',400)
        except psycopg.errors.InsufficientPrivilege:return error('UNAVAILABLE',404)
        except (psycopg.Error,RuntimeError):return error('FETCH_UNAVAILABLE',503)
