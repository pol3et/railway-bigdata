from urllib.parse import urlencode
import asyncio
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient


def url(target):
    return '/api/artifacts/'+'a'*64+'/pages/3?'+urlencode(dict(size='view',evidence=target['evidence_id'],**{k:target[k] for k in ('run_id','passage_id','read_handle','start','end')}))


def client(data=b'png'):
    from railway_engine.api.evidence.documents_http import register_document_routes
    class Viewer:
        calls=0
        async def page(self,*args,**kwargs): self.calls+=1;return data
    app=FastAPI();viewer=Viewer();register_document_routes(app,viewer)
    return TestClient(app),viewer


def test_image_response_is_private(target):
    c,v=client();result=c.get(url(target))
    assert result.status_code==200 and result.content==b'png' and v.calls==1
    assert result.headers['cache-control']=='private, no-store' and result.headers['content-type']=='image/png'


@pytest.mark.parametrize('query',['&size=thumb','&run_id=other','&path=/etc/passwd','&boxes=0,0,1,1','&url=https://example.invalid','&start=01','&end=1.0'])
def test_bad_query_is_rejected_before_any_bytes(target,query):
    c,v=client();result=c.get(url(target)+query)
    assert result.status_code==400 and v.calls==0


@pytest.mark.parametrize('change',['uuid','handle','start','end','page','sha','size'])
def test_noncanonical_ids_offsets_hashes_refuse(target,change):
    c,v=client();request=url(target)
    if change=='uuid': request=request.replace(target['run_id'],target['run_id'].upper())
    if change=='handle': request=request.replace(target['read_handle'],'other')
    if change=='start': request=request.replace('start=0','start=-1')
    if change=='end': request=request.replace('end=8','end=0')
    if change=='page': request=request.replace('/pages/3','/pages/03')
    if change=='sha': request=request.replace('a'*64,'A'*64)
    if change=='size': request=request.replace('size=view','size=thumb')
    assert c.get(request).status_code==400 and v.calls==0


def test_image_size_bounded(target):
    c,v=client(b'x'*(20*1024*1024+1));r=c.get(url(target))
    assert r.status_code==413 and r.json()==dict(code='TOO_LARGE')


def test_unexpected_storage_error_never_leaks(target):
    from railway_engine.api.evidence.documents_http import register_document_routes
    class Viewer:
        async def page(self,*a,**kw):raise RuntimeError('private storage path')
    app=FastAPI();register_document_routes(app,Viewer())
    r=TestClient(app).get(url(target))
    assert r.status_code==503 and r.json()==dict(code='STORAGE_UNAVAILABLE')
