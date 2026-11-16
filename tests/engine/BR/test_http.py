from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from railway_engine.api.stream.http import create_app

class Store:
    scope={}
    def reconcile(self): pass
    def snapshot(self, rid): return {}

@pytest.fixture
def client():
    return TestClient(create_app(Store(),origin='http://testserver'),raise_server_exceptions=False)

@pytest.mark.parametrize('method,path', [('put','/api/reports/'+str(uuid4())+'/layout'),('post','/api/feedback')])
def test_origin(client,method,path):
    assert getattr(client,method)(path,json={}).status_code==403

@pytest.mark.parametrize('method,path',[('put','/api/reports/'+str(uuid4())+'/layout'),('post','/api/feedback')])
def test_size(client,method,path):
    assert getattr(client,method)(path,content=b'x'*131073,headers={'origin':'http://testserver'}).status_code==413

@pytest.mark.parametrize('payload',[{},None,[],{'client_request_id':'bad'}])
def test_bad_shape(client,payload):
    assert client.put('/api/reports/'+str(uuid4())+'/layout',json=payload,headers={'origin':'http://testserver'}).status_code==400

import psycopg
from railway_engine.api.evidence.reports_http import create_router
from fastapi import FastAPI
@pytest.mark.parametrize('error,status',[(psycopg.errors.QueryCanceled,504),(psycopg.errors.LockNotAvailable,504),(psycopg.OperationalError,503),(psycopg.errors.InsufficientPrivilege,404),(psycopg.errors.SerializationFailure,409)])
def test_storage_statuses(error,status):
    class Service:
        def save_layout(self,*args):raise error('synthetic')
        def feedback(self,*args):raise error('synthetic')
    app=FastAPI();app.include_router(create_router(Service(),'http://testserver'))
    client=TestClient(app)
    assert client.post('/api/feedback',json={},headers={'origin':'http://testserver'}).status_code==status
