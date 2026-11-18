import asyncio
from datetime import UTC,datetime,timedelta
import importlib.util
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from railway_engine.tools.web.service import WebSearch
from .test_provider import QUERY


def admission():
    return {k:str(uuid4()) for k in ('workspace_id','user_id','conversation_id','report_id','offer_id','client_request_id')}|dict(offer_version=1,deadline_at=(datetime.now(UTC)+timedelta(seconds=20)).isoformat())


class MemoryLedger:
    """Transaction boundary double; SQL semantics are exercised in test_ledger."""
    def __init__(self):self.row=None;self.settlements=[]
    def reserve(self,a):
        if self.row:return dict(self.row,dispatch=False)
        self.row=dict(attempt_id=str(uuid4()),status='running',leads=[],error=None,usage=dict(reserved_credits=2,
            reported_credits=None,usage_known=False,latency_ms=0,provider_result_count=None,result_count=0,rejected_count=0))
        return dict(self.row,dispatch=True,query=QUERY,provider='tavily',provider_config={})
    def settle(self,a,p):
        self.settlements.append(p)
        self.row={k:p[k] for k in ('attempt_id','status','leads','error')}|dict(usage=dict(reserved_credits=2,
            reported_credits=p['reported_credits'],usage_known=p['reported_credits'] is not None,
            latency_ms=p['latency_ms'],provider_result_count=p['provider_result_count'],result_count=len(p['leads']),rejected_count=p['rejected_count']))
        return self.row
    def health(self):pass


class Provider:
    available=True
    name='tavily'
    settings={}
    def __init__(self):self.calls=0
    async def search(self,q,*,deadline):
        self.calls+=1
        return dict(leads=[],reported_credits=2,provider_result_count=0,rejected_count=0,provider_request_id='recorded')


def test_one_click_replay_and_missing_key_are_zero_model_calls():
    async def run():
        l=MemoryLedger();p=Provider();s=WebSearch(l,p);a=admission()
        assert s.skill_run.skill.id=='web-search' and s.skill_run.limits['model_calls']==0
        assert (await s.search(QUERY,a,asyncio.Event()))['status']=='empty'
        await s.search(QUERY,a,asyncio.Event())
        assert p.calls==1
        l=MemoryLedger();p=Provider();p.available=False
        assert (await WebSearch(l,p).search(QUERY,a,asyncio.Event()))['usage']['reported_credits']==0
        assert p.calls==0
    asyncio.run(run())


def test_cancel_before_and_after_dispatch():
    async def run():
        l=MemoryLedger();p=Provider();cancel=asyncio.Event();cancel.set()
        r=await WebSearch(l,p).search(QUERY,admission(),cancel)
        assert r['usage']['reported_credits']==0 and p.calls==0
        class Slow(Provider):
            async def search(self,q,*,deadline):
                self.calls+=1;cancel.set();await asyncio.sleep(10)
        cancel.clear();p=Slow();l=MemoryLedger()
        r=await WebSearch(l,p).search(QUERY,admission(),cancel)
        assert r['status']=='cancelled' and r['usage']['reported_credits'] is None and p.calls==1
    asyncio.run(run())


def test_private_mcp_rejects_browser_wrong_tool_and_oversized():
    assert importlib.util.find_spec('railway_engine.tools.web.http'), 'private transport missing'
    from railway_engine.tools.web.http import create_app
    l=MemoryLedger();p=Provider()
    with TestClient(create_app(WebSearch(l,p))) as client:
        assert client.get('/health').json()['availability']=='available'
        assert p.calls==0
        body=dict(jsonrpc='2.0',id='one',method='tools/call',params=dict(name='web_search',arguments=QUERY,_meta={'railway/context':admission()}))
        assert client.post('/mcp',json=body,headers={'origin':'https://browser.example'}).status_code==403
        body['params']['name']='stats_query'
        assert 'error' in client.post('/mcp',json=body).json()
        assert client.post('/mcp',content='x'*8193).status_code==413
        assert p.calls==0


def test_private_mcp_initialization_and_tool_discovery():
    from railway_engine.tools.web.http import create_app
    with TestClient(create_app(WebSearch(MemoryLedger(),Provider()))) as client:
        init=client.post('/mcp',json=dict(jsonrpc='2.0',id=1,method='initialize',params=dict(protocolVersion='2025-11-25',capabilities={},clientInfo=dict(name='test',version='1'))))
        assert init.json()['result']['protocolVersion']=='2025-11-25'
        assert client.post('/mcp',json=dict(jsonrpc='2.0',method='notifications/initialized')).status_code==202
        tools=client.post('/mcp',json=dict(jsonrpc='2.0',id=2,method='tools/list',params={})).json()['result']['tools']
        assert [t['name'] for t in tools]==['web_search']
        assert tools[0]['inputSchema']['additionalProperties'] is False


def test_api_uses_server_query_identity_and_validates_before_call():
    assert importlib.util.find_spec('railway_engine.api.evidence.web_search'), 'API boundary missing'
    from fastapi import FastAPI
    from railway_engine.api.evidence.web_search import register_web_search_routes
    a=admission();calls=[]
    class Store:
        scope={k:a[k] for k in ('workspace_id','user_id')}
        def web_read(self,p):
            return dict(offer=dict(query=QUERY,offer_version=1),attempts=[],budget={},availability='available',keeps=[])
        def web_keep(self,p):return dict(state='pending_capture')
    async def transport(q,context):calls.append((q,context));return dict(status='empty')
    app=FastAPI();register_web_search_routes(app,Store(),'https://rail.example',transport=transport)
    body={k:a[k] for k in ('conversation_id','report_id','offer_id','offer_version','client_request_id')}
    with TestClient(app) as client:
        assert client.post('/api/web-search',json=body).status_code==403
        assert client.post('/api/web-search',json=body|dict(query='private text'),headers={'origin':'https://rail.example'}).status_code==400
        assert client.post('/api/web-search',json=body,headers={'origin':'https://rail.example'}).status_code==200
        assert calls[0][0]==QUERY and calls[0][1]['user_id']==a['user_id']
        assert client.get('/api/web-search/offers/'+a['offer_id'],params=[('conversation_id',a['conversation_id']),('report_id',a['report_id']),('report_id',a['report_id'])]).status_code==400


def test_stream_middleware_preserves_web_error_envelope():
    from railway_engine.api.stream.http import create_app
    client=TestClient(create_app(object(),origin='https://rail.example'))
    r=client.post('/api/web-search',json={})
    assert r.status_code==403 and r.json()['error']['code']=='ORIGIN_DENIED'


def test_paid_action_is_never_offered_in_model_tool_schema():
    from railway_engine.runtime.loop.service import definitions
    tool=definitions(['final_answer'])[0]
    actions=tool['parameters']['properties']['next_actions']['items']['properties']['kind']['enum']
    assert 'search_web' not in actions
    with pytest.raises(ValueError,match='Host-only'):
        definitions(['web_search'])


def test_api_transport_advertises_streamable_http_response_types(monkeypatch):
    import httpx
    from railway_engine.api.evidence.web_search import transport
    observed=[]
    receipt=dict(attempt_id=str(uuid4()),status='empty',leads=[],error=None,
        usage=dict(reserved_credits=2,reported_credits=2,usage_known=True,latency_ms=1,
            provider_result_count=0,result_count=0,rejected_count=0))
    def respond(request):
        observed.append(request)
        return httpx.Response(200,json=dict(jsonrpc='2.0',id='test',result=dict(structuredContent=receipt)))
    client=httpx.AsyncClient
    monkeypatch.setattr(httpx,'AsyncClient',lambda **kw:client(transport=httpx.MockTransport(respond),**kw))
    assert asyncio.run(transport(QUERY,admission()))==receipt
    assert set(observed[0].headers['accept'].split(', '))=={'application/json','text/event-stream'}


def test_service_never_dispatches_a_provider_different_from_reserved_consent():
    class BoundLedger(MemoryLedger):
        def reserve(self,a):
            return super().reserve(a)|dict(provider='duckduckgo',provider_config={})
    async def run():
        p=Provider();p.name='tavily';p.settings={}
        receipt=await WebSearch(BoundLedger(),p).search(QUERY,admission(),asyncio.Event())
        assert p.calls==0 and receipt['status']=='blocked'
        assert receipt['error']['code']=='REQUEST_CONFLICT'
    asyncio.run(run())


def test_free_failure_has_known_zero_cost():
    class Free(Provider):
        name='duckduckgo'
        settings={}
        async def search(self,q,*,deadline):raise TimeoutError()
    class BoundLedger(MemoryLedger):
        def reserve(self,a):
            row=super().reserve(a)|dict(provider='duckduckgo',provider_config={})
            row['usage']['reserved_credits']=0
            return row
    async def run():
        r=await WebSearch(BoundLedger(),Free()).search(QUERY,admission(),asyncio.Event())
        assert r['status']=='timeout' and r['usage']['reported_credits']==0
        assert 'charge may' not in r['error']['message']
    asyncio.run(run())


def test_sql_budget_change_does_not_require_provider_restart_but_transport_change_does():
    async def run():
        class BoundLedger(MemoryLedger):
            def reserve(self,a):
                return super().reserve(a)|dict(provider_config=dict(call_credits=2,campaign_credits=6))
        p=Provider();p.settings=dict(call_credits=2,campaign_credits=50)
        receipt=await WebSearch(BoundLedger(),p).search(QUERY,admission(),asyncio.Event())
        assert receipt['status']=='empty' and p.calls==1
        p=Provider();p.settings=dict(call_credits=1,campaign_credits=6)
        receipt=await WebSearch(BoundLedger(),p).search(QUERY,admission(),asyncio.Event())
        assert receipt['status']=='blocked' and p.calls==0
    asyncio.run(run())
