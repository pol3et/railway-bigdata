"""Consented API -> private MCP -> PostgreSQL -> free leads -> acquisition Keep."""
import json
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient
import httpx
import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo

from railway_engine.api.evidence.web_search import register_web_search_routes
from railway_engine.api.stream.store import Store
from railway_engine.tools.web.duckduckgo import DuckDuckGoProvider
from railway_engine.tools.web.http import create_app
from railway_engine.tools.web.ledger import Ledger
from railway_engine.tools.web.service import WebSearch
from .test_ledger import database, scenario
from .test_provider_ledger import activate, policy_for


def test_free_search_end_to_end_preserves_evidence_and_keep_authority(database,scenario):
    policy=policy_for()
    db,c,ctx,p,a=activate(scenario,policy)
    web_role='ddg_web_'+uuid4().hex
    api_role='ddg_api_'+uuid4().hex
    for name,capability in ((web_role,'rail_web_executor'),(api_role,'app_rw')):
        db.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT').format(sql.Identifier(name)))
        db.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier(capability),sql.Identifier(name)))
    def evidence():
        return db.execute('SELECT (SELECT count(*) FROM stats.observation),(SELECT count(*) FROM raw.evidence),(SELECT count(*) FROM ops.model_call)').fetchone()
    before=evidence()
    calls=[]
    async def network(query,*,timeout_s):
        calls.append(query)
        return dict(status='ok',results=[dict(title='Transport report',href='https://www.ksh.hu/stadat_files/sza/en/sza0016.html',body='Reference only')])
    provider=DuckDuckGoProvider(policy['providers']['duckduckgo'],runner=network)
    web=create_app(WebSearch(Ledger(make_conninfo(database,user=web_role)),provider))
    async def transport(query,admission):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=web),base_url='http://rail-web') as client:
            response=await client.post('/mcp',json=dict(jsonrpc='2.0',id='system',method='tools/call',params=dict(
                name='web_search',arguments=query,_meta={'railway/context':admission})))
            assert response.status_code==200,response.text
            return response.json()['result']['structuredContent']
    async def available():return 'available'
    api=FastAPI()
    store=Store(make_conninfo(database,user=api_role),None,c['workspace_id'],c['user_id'])
    register_web_search_routes(api,store,'https://rail.example',transport=transport,availability=available)
    body={k:a[k] for k in ('conversation_id','report_id','offer_id','offer_version','client_request_id')}
    headers={'origin':'https://rail.example'}
    try:
        with TestClient(api) as client:
            view=client.get('/api/web-search/offers/'+a['offer_id'],params={k:a[k] for k in ('conversation_id','report_id')})
            assert view.status_code==200 and view.json()['budget']['call_credits']==0
            assert calls==[]
            assert client.post('/api/web-search',json=body).status_code==403
            receipt=client.post('/api/web-search',json=body,headers=headers).json()
            assert receipt['status']=='ok' and receipt['usage']['reported_credits']==0
            assert len(calls)==1
            assert client.post('/api/web-search',json=body,headers=headers).json()==receipt
            assert len(calls)==1
            lead=receipt['leads'][0]
            keep_body={k:a[k] for k in ('conversation_id','report_id')}|dict(lead_id=lead['lead_id'],client_request_id=str(uuid4()))
            keep=client.post('/api/web-search/keep',json=keep_body,headers=headers).json()
            assert keep['state']=='pending_capture' and keep['fetch_request_id'] is None
            assert client.post('/api/web-search/keep',json=keep_body,headers=headers).json()==keep
            assert evidence()==before
            with psycopg.connect(make_conninfo(database,user=web_role)) as executor:
                with pytest.raises(psycopg.errors.InsufficientPrivilege):
                    executor.execute('SELECT * FROM stats.observation LIMIT 1')
            print(json.dumps(dict(proof='api-mcp-ledger-keep',provider='duckduckgo',network_calls=len(calls),
                                 credits=0,evidence_unchanged=True,model_calls=0,keep=keep['state'])))
    finally:
        for name in (api_role,web_role):
            db.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(name)))
