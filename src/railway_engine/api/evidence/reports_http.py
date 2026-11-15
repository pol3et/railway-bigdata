"""Bounded mutation ingress. Identity comes exclusively from the server store."""
import asyncio
import json
from uuid import UUID
import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse


def create_router(service, origin=None):
    router=APIRouter()
    async def execute(request, action):
        if origin is not None and request.headers.get('origin')!=origin:
            return JSONResponse({'code':'ORIGIN_DENIED'},status_code=403)
        try:
            data=bytearray()
            async for chunk in request.stream():
                if len(data)+len(chunk)>128*1024:
                    return JSONResponse({'code':'BODY_TOO_LARGE'},status_code=413)
                data.extend(chunk)
            payload=json.loads(data)
            return await asyncio.to_thread(action,payload)
        except (psycopg.errors.QueryCanceled,psycopg.errors.LockNotAvailable):
            return JSONResponse({'code':'DATABASE_TIMEOUT'},status_code=504)
        except psycopg.errors.SerializationFailure:
            return JSONResponse({'code':'CONFLICT'},status_code=409)
        except psycopg.errors.InsufficientPrivilege:
            return JSONResponse({'code':'UNAVAILABLE'},status_code=404)
        except (ValueError,psycopg.errors.InvalidParameterValue):
            return JSONResponse({'code':'INVALID_REQUEST'},status_code=400)
        except psycopg.Error:
            return JSONResponse({'code':'STORAGE_UNAVAILABLE'},status_code=503)
    @router.put('/api/reports/{report_id}/layout')
    async def layout(report_id:str,request:Request):
        def action(payload):
            UUID(report_id)
            return service.save_layout(report_id,payload)
        return await execute(request,action)
    @router.post('/api/feedback')
    async def feedback(request:Request):
        return await execute(request,service.feedback)
    return router
