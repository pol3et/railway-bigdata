"""Bounded mutation ingress. Identity comes exclusively from the server store."""
import asyncio
import json
from uuid import UUID
import psycopg
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse


def create_router(service, origin=None):
    router=APIRouter()
    async def execute(request, action, *, read=False):
        if not read and origin is not None and request.headers.get('origin')!=origin:
            return JSONResponse({'code':'ORIGIN_DENIED'},status_code=403)
        try:
            if read:
                return JSONResponse(await asyncio.to_thread(action),headers={'Cache-Control':'private, no-store'})
            data=bytearray()
            async for chunk in request.stream():
                if len(data)+len(chunk)>128*1024:
                    return JSONResponse({'code':'BODY_TOO_LARGE'},status_code=413)
                data.extend(chunk)
            payload=json.loads(data)
            return await asyncio.to_thread(action,payload)
        except (psycopg.errors.QueryCanceled,psycopg.errors.LockNotAvailable):
            return JSONResponse({'code':'DATABASE_TIMEOUT'},status_code=504)
        except psycopg.errors.SerializationFailure as exc:
            detail={}
            try: detail=json.loads(exc.diag.message_detail or '{}')
            except (ValueError,AttributeError): pass
            if detail.get('code')=='STALE_HEAD' and all(type(detail.get(k)) is int for k in ('expected_head','actual_head')):
                return JSONResponse({k:detail[k] for k in ('code','expected_head','actual_head')},status_code=409)
            return JSONResponse({'code':'RUN_ACTIVE' if detail.get('code')=='RUN_ACTIVE' else 'CONFLICT'},status_code=409)
        except psycopg.errors.InsufficientPrivilege:
            return JSONResponse({'code':'UNAVAILABLE'},status_code=404)
        except (ValueError,psycopg.errors.InvalidParameterValue,psycopg.errors.InvalidTextRepresentation,psycopg.errors.NumericValueOutOfRange):
            return JSONResponse({'code':'INVALID_REQUEST'},status_code=400)
        except psycopg.Error:
            return JSONResponse({'code':'STORAGE_UNAVAILABLE'},status_code=503)

    def query(request, allowed):
        pairs=list(request.query_params.multi_items())
        if len(pairs)!=len(set(k for k,v in pairs)) or any(k not in allowed for k,v in pairs):
            raise ValueError('Invalid query')
        return dict(pairs)

    @router.get('/api/reports')
    async def listing(request:Request):
        def action():
            p=query(request,{'cursor','limit','status'})
            return service.list_reports(limit=int(p.get('limit','50')),status=p.get('status','active'),cursor=p.get('cursor'))
        return await execute(request,action,read=True)

    @router.get('/api/reports/{report_id}/versions')
    async def versions(report_id:str,request:Request):
        def action():
            p=query(request,{'limit'}); UUID(report_id)
            return service.versions(report_id,limit=int(p.get('limit','100')))
        return await execute(request,action,read=True)

    @router.get('/api/reports/{report_id}/versions/{version}')
    async def preview(report_id:str,version:str,request:Request):
        def action():
            query(request,set()); UUID(report_id)
            return service.preview(report_id,int(version))
        return await execute(request,action,read=True)

    @router.patch('/api/reports/{report_id}')
    async def rename(report_id:str,request:Request):
        return await execute(request,lambda p:service.rename(report_id,p))

    @router.post('/api/reports/{report_id}/trash')
    async def trash(report_id:str,request:Request):
        return await execute(request,lambda p:service.trash(report_id,p))

    @router.post('/api/reports/{report_id}/restore-from-trash')
    async def untrash(report_id:str,request:Request):
        return await execute(request,lambda p:service.restore_from_trash(report_id,p))

    @router.post('/api/reports/{report_id}/restore')
    async def restore(report_id:str,request:Request):
        return await execute(request,lambda p:service.restore(report_id,p))

    @router.post('/api/reports/{report_id}/items/{widget_id}/remove')
    async def remove(report_id:str,widget_id:str,request:Request):
        return await execute(request,lambda p:service.remove_widget(report_id,widget_id,p))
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
