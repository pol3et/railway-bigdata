"""Test-only container entrypoints; production has no recorded-provider flag."""
import asyncio
import json
import os
from pathlib import Path
import sys

import httpx
import uvicorn


def main():
    if sys.argv[1]=='web':
        from railway_engine.tools.web.http import create_app
        from railway_engine.tools.web.service import WebSearch
        from railway_engine.tools.web.provider import TavilyProvider
        from railway_engine.tools.web.settings import load_key
        from railway_engine.tools.web.ledger import Ledger
        mode=os.environ['WS_MODE']
        if mode=='live':provider=TavilyProvider(load_key())
        else:
            async def recorded(request):
                query=json.loads(request.content)['query']
                if query=='fixture:error':return httpx.Response(500,text='Do not disclose this provider error')
                if query=='fixture:timeout':raise httpx.ReadTimeout('synthetic timeout')
                fixture=json.loads(Path('/app/tests/fixtures/WS/search.json').read_text())
                if query=='fixture:empty':fixture['results']=[]
                return httpx.Response(200,json=fixture)
            provider=TavilyProvider(None if mode=='missing-key' else load_key(),client=httpx.AsyncClient(transport=httpx.MockTransport(recorded)))
        provider.settings=json.loads(Path('/app/config/roles.yaml').read_text())['external_search']['providers']['tavily']
        app=create_app(WebSearch(Ledger(os.environ['RAIL_WEB_SEARCH_DATABASE_URL']),provider));port=8003
    else:
        from fastapi.responses import HTMLResponse,FileResponse
        from railway_engine.api.stream.http import create_app
        from railway_engine.api.stream.store import Store
        fixture=json.loads(Path('/proof/fixture.json').read_text())
        store=Store('postgresql://ws_api@database:5432/railway','postgresql://ws_agent@database:5432/railway',fixture['workspace_id'],fixture['user_id'])
        app=create_app(store,origin='http://localhost:3503');port=8000
        @app.get('/fixture')
        async def fixture_data():return fixture
        @app.get('/proof.js')
        async def script():return FileResponse('/proof/proof.js',media_type='text/javascript')
        @app.get('/')
        async def page():return HTMLResponse('<!doctype html><html><meta charset="utf-8"><title>Web search system proof</title><style>body{font:16px system-ui;max-width:780px;margin:40px auto;padding:16px}button{padding:10px;margin:8px}li{margin:16px 0}small{display:block}</style><div id="root"></div><script src="/proof.js"></script></html>')
    uvicorn.run(app,host='0.0.0.0',port=port,access_log=False)


if __name__=='__main__':main()
