from uuid import uuid4
from urllib.parse import urlencode

import pytest
from fastapi.testclient import TestClient
from railway_engine.api.stream.store import Store
from railway_engine.api.stream.http import create_app
from tests.engine.SV.conftest import target_for


def url(t, **extra):
    return '/api/editions/'+t['edition_id']+'/window?'+urlencode(dict(cell=t['evidence_id'], **{k:t[k] for k in ('run_id','reading_id','fetch_id')}, **extra))


def client_for(f, context=None):
    c=context or f.context
    return TestClient(create_app(Store(f.api_url,f.api_url,c['workspace_id'],c['user_id'])))


def test_route_opens_pinned_window_and_metadata(configured):
    t=target_for(configured);client=client_for(configured)
    response=client.get(url(t))
    assert response.status_code==200,response.text
    assert response.headers['cache-control']=='private, no-store'
    assert response.json()['target']==t
    assert response.json()['window']['source_hash']==t['artifact_sha']
    metadata=client.get('/api/evidence/'+t['evidence_id']+'?run_id='+t['run_id']).json()
    assert metadata['captures'][0]['source_target']==t


@pytest.mark.parametrize('query', ['&rows_before=-1','&rows_after=51','&rows_before=true','&rows_after=1.0','&cell=extra','&run_id=extra','&url=https://example.test','&path=../../secret','&columns=OBS_VALUE'])
def test_query_refuses_before_storage(configured,query):
    response=client_for(configured).get(url(target_for(configured))+query)
    assert response.status_code==400,response.text
    assert response.json()=={'code':'INVALID_REQUEST'}
    assert response.headers['cache-control']=='private, no-store'


def test_required_ids_and_foreign_scope(configured):
    t=target_for(configured);client=client_for(configured)
    for key in ('run_id','reading_id','fetch_id'):
        response=client.get(url(t).replace(key+'='+t[key],''))
        assert response.status_code==400
    assert client.get(url(t|{'run_id':str(uuid4())})).status_code==404
    assert client_for(configured,configured.context|{'workspace_id':str(uuid4())}).get(url(t)).status_code==404


def test_storage_failure_is_sanitized(configured,monkeypatch):
    monkeypatch.setenv('RAIL_EVIDENCE_DATABASE_URL','host=127.0.0.1 port=1 dbname=sv')
    response=client_for(configured).get(url(target_for(configured)))
    assert response.status_code==503 and response.json()=={'code':'STORAGE_UNAVAILABLE'}
