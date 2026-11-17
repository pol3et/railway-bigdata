from uuid import uuid4
import pytest
import psycopg
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.fixture
def endpoint():
    from railway_engine.api.evidence.fetch_http import register_fetch_routes
    class Store:
        def __init__(self): self.calls = []; self.error = None
        def fetch_request(self, payload):
            self.calls.append(payload)
            if self.error: raise self.error
            return dict(duplicate=False, status=dict(request_id=payload['request_id'], state='queued'))
        def fetch_status(self, request, conversation): return dict(state='parsed', request_id=request)
        def fetch_by_offer(self, offer, conversation): return None
    store = Store(); app = FastAPI()
    register_fetch_routes(app, store, 'http://testserver')
    payload = dict(conversation_id=str(uuid4()), request_id=str(uuid4()), offer_id=str(uuid4()))
    return TestClient(app), store, payload


def test_fetch_requires_origin_and_only_a_typed_offer(endpoint):
    client, store, payload = endpoint
    assert client.post('/api/fetch', json=payload).status_code == 403
    for addition in ({'url':'https://example.invalid'}, {'link_id':str(uuid4())}, {'snapshot_sha256':'a'*64}, {'purpose':'store_document'}):
        assert client.post('/api/fetch', json=payload | addition, headers={'origin':'http://testserver'}).status_code == 400
    assert store.calls == []
    response = client.post('/api/fetch', json=payload, headers={'origin':'http://testserver'})
    assert response.status_code == 202 and store.calls == [payload]
    assert response.headers['cache-control'] == 'private, no-store'


def test_read_and_reload_do_not_enqueue(endpoint):
    client, store, payload = endpoint
    query = '?conversation_id=' + payload['conversation_id']
    assert client.get('/api/fetch/' + payload['request_id'] + query).json()['state'] == 'parsed'
    response = client.get('/api/fetch/offers/' + payload['offer_id'] + query)
    assert response.status_code == 200 and response.json() == {'status':None}
    assert response.headers['cache-control'] == 'private, no-store'
    assert client.get('/api/fetch/' + payload['request_id'] + query + '&url=x').status_code == 400
    assert client.get('/api/fetch/offers/' + payload['offer_id'] + query + query.replace('?', '&')).status_code == 400
    assert store.calls == []


@pytest.mark.parametrize('data', [b'', b'{}', b'[]', b'{"offer_id":"a","offer_id":"b"}', b'NaN'])
def test_invalid_json_cannot_start_work(endpoint, data):
    client, store, _ = endpoint
    response = client.post('/api/fetch', content=data, headers={'origin':'http://testserver'})
    assert response.status_code == 400 and store.calls == []
    assert response.headers['cache-control'] == 'private, no-store'


def test_oversized_body_is_413(endpoint):
    client, store, _ = endpoint
    response = client.post('/api/fetch', content=b' '*8193, headers={'origin':'http://testserver'})
    assert response.status_code == 413 and store.calls == []


@pytest.mark.parametrize('error,code', [(psycopg.errors.InsufficientPrivilege('private'),404),
    (psycopg.errors.SerializationFailure('private'),409), (RuntimeError('private'),503)])
def test_errors_are_private_and_sanitized(endpoint, error, code):
    client, store, payload = endpoint; store.error = error
    response = client.post('/api/fetch', json=payload, headers={'origin':'http://testserver'})
    assert response.status_code == code
    assert 'private' not in response.text
    assert response.headers['cache-control'] == 'private, no-store'


def test_policy_refusal_is_a_durable_status(endpoint):
    client, store, payload = endpoint
    store.fetch_request = lambda _: dict(duplicate=False,status=dict(state='failed', error_code='ROBOTS_DENIED'))
    assert client.post('/api/fetch', json=payload, headers={'origin':'http://testserver'}).status_code == 422


def test_full_application_boundary_preserves_private_fetch_errors(endpoint):
    from railway_engine.api.stream.http import create_app
    _,store,payload=endpoint
    client=TestClient(create_app(store,origin='http://testserver'))
    for path,method in [('/api/fetch','POST'),('/api/fetch','DELETE')]:
        response=client.request(method,path,json=payload)
        assert response.status_code in (403,405)
        assert response.headers.get('cache-control')=='private, no-store'
    assert store.calls==[]
