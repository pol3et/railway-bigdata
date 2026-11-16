from uuid import uuid4
from fastapi import FastAPI
from fastapi.testclient import TestClient


def test_fetch_requires_origin_known_id_and_closed_arguments():
    from railway_engine.api.evidence.fetch_http import register_fetch_routes
    class Store:
        calls=[]
        def fetch_request(self,p):
            self.calls.append(p);return dict(status='accepted',request_id=p['request_id'])
        def fetch_status(self,r,c): return dict(status='ready',request_id=r)
    s=Store();app=FastAPI();register_fetch_routes(app,s,'http://testserver');client=TestClient(app)
    p=dict(conversation_id=str(uuid4()),request_id=str(uuid4()),link_id=str(uuid4()),purpose='store_document',page_hint=None,reason=None)
    assert client.post('/api/fetch',json=p).status_code==403
    assert client.post('/api/fetch',json=p|dict(url='https://example.invalid'),headers={'origin':'http://testserver'}).status_code==400
    assert s.calls==[]
    r=client.post('/api/fetch',json=p,headers={'origin':'http://testserver'})
    assert r.status_code==202 and s.calls==[p]
    assert client.get('/api/fetch/'+p['request_id']+'?conversation_id='+p['conversation_id']).json()['status']=='ready'
    assert client.get('/api/fetch/'+p['request_id']+'?conversation_id='+p['conversation_id']+'&url=x').status_code==400
