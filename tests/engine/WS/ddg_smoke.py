"""Headless dependency/worker/MCP smoke; run with outbound networking disabled."""
import asyncio
from datetime import UTC,datetime,timedelta
from importlib.metadata import version
import json
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from railway_engine.tools.web.http import create_app
from railway_engine.tools.web.service import WebSearch
from railway_engine.tools.web.settings import configured_provider


class MemoryLedger:
    def __init__(self,query,config):self.query=query;self.config=config;self.row=None
    def health(self):pass
    def reserve(self,a):
        if self.row:return self.row|dict(dispatch=False)
        self.row=dict(attempt_id=str(uuid4()),status='running',leads=[],error=None,usage=dict(
            reserved_credits=0,reported_credits=0,usage_known=True,latency_ms=0,
            provider_result_count=None,result_count=0,rejected_count=0))
        return self.row|dict(dispatch=True,query=self.query,provider='duckduckgo',provider_config=self.config)
    def settle(self,a,p):
        self.row={k:p[k] for k in ('attempt_id','status','leads','error')}|dict(usage=dict(
            reserved_credits=0,reported_credits=p['reported_credits'],usage_known=True,latency_ms=p['latency_ms'],
            provider_result_count=p['provider_result_count'],result_count=len(p['leads']),rejected_count=p['rejected_count']))
        return self.row


def main():
    assert version('ddgs')=='9.16.1' and version('primp')=='2.0.1'
    query=dict(query='KSH interurban passenger transport',preferred_domains=['ksh.hu'],start_date=None,end_date=None)
    provider=configured_provider()
    assert provider.name=='duckduckgo'
    original=asyncio.create_subprocess_exec
    children=[]
    async def spawn(executable,worker,**kwargs):
        assert Path(worker).name=='ddg_worker.py'
        assert set(kwargs['env'])=={'PYTHONDONTWRITEBYTECODE'}
        child=await original(executable,str(Path(__file__).with_name('recorded_ddg_worker.py')),**kwargs)
        children.append(child)
        return child
    asyncio.create_subprocess_exec=spawn
    ledger=MemoryLedger(query,provider.settings)
    a={k:str(uuid4()) for k in ('workspace_id','user_id','conversation_id','report_id','offer_id','client_request_id')}|dict(
        offer_version=1,deadline_at=(datetime.now(UTC)+timedelta(seconds=20)).isoformat())
    body=dict(jsonrpc='2.0',id='smoke',method='tools/call',params=dict(name='web_search',arguments=query,_meta={'railway/context':a}))
    try:
        with TestClient(create_app(WebSearch(ledger,provider))) as client:
            assert client.get('/health').json()['availability']=='available'
            assert children==[]
            response=client.post('/mcp',json=body)
            assert response.status_code==200,response.text
            receipt=response.json()['result']['structuredContent']
            assert receipt['status']=='ok' and receipt['usage']['reported_credits']==0,receipt
            assert receipt['leads'][0]['untrusted'] is True
            assert client.post('/mcp',json=body).json()['result']['structuredContent']==receipt
            assert len(children)==1 and children[0].returncode==0
            assert client.post('/mcp',json=body,headers={'origin':'https://browser.example'}).status_code==403
        print(json.dumps(dict(smoke='headless-ddg-worker-mcp',ddgs=version('ddgs'),primp=version('primp'),
                              credits=0,worker_processes=1,worker_reaped=True,replay='no dispatch',network='faked')))
    finally:
        asyncio.create_subprocess_exec=original


if __name__=='__main__':main()
