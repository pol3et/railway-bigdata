"""Same-origin local-user decisions; no decision tool is exposed to the model."""
import asyncio
import json
from uuid import UUID

from fastapi import Request
from fastapi.responses import JSONResponse

from . import ApprovalService


def register(app, store):
    service = ApprovalService(store)

    def response(value):
        return JSONResponse(value, status_code=200 if value.get('ok', True) else 409,
                            headers={'Cache-Control': 'private, no-store'})

    @app.get('/api/reports/{report_id}/approvals')
    async def proposals(report_id: str):
        UUID(report_id)
        return response(dict(items=await asyncio.to_thread(service.list, report_id)))

    @app.post('/api/approvals/{proposal_id}/decision')
    async def decide(proposal_id: str, request: Request):
        UUID(proposal_id)
        raw = bytearray()
        async for chunk in request.stream():
            raw.extend(chunk)
            if len(raw) > 1024:
                raise ValueError('Decision too large')
        body = json.loads(raw)
        if not isinstance(body, dict) or set(body) != {'decision', 'preview_sha256'} or body['decision'] not in ('accepted', 'rejected'):
            raise ValueError('Invalid decision')
        sha = body['preview_sha256']
        if not isinstance(sha, str) or len(sha) != 64 or any(c not in '0123456789abcdef' for c in sha):
            raise ValueError('Invalid preview digest')
        return response(await asyncio.to_thread(service.decide, proposal_id, body['decision'], body['preview_sha256']))

    @app.post('/api/approvals/{proposal_id}/execute')
    async def execute(proposal_id: str):
        UUID(proposal_id)
        return response(await asyncio.to_thread(service.execute, proposal_id))
