"""Real HTTP decisions publish report history and refuse unauthorised execution."""
from uuid import uuid4

import psycopg
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from railway_engine.api.stream.http import create_app
from railway_engine.api.stream.store import Store
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.widgets.versions import WidgetVersions
from tests.engine.W.helpers import Harness, create, rescale


def test_http_decision_requires_origin_and_preview_then_applies_once(database_url, monkeypatch):
    with psycopg.connect(database_url, autocommit=True) as db:
        h = Harness(db)
        boot = h.store._call('conv.stream_bootstrap', h.context, dict(client_request_id=uuid4().hex, title='Approval fixture'))
        h.context['conversation_id'] = boot['conversation_id']
        h.run = h.new_run(h.turn)
        h.left = h.source([('A', '2010', '20'), ('A', '2011', '25')])
        versions = WidgetVersions(db)
        first = create(versions, h)
        wid = first['spec']['id']
        context = h.ctx(1)
        refusal = WorkspaceTools(versions).call('step_rescale', rescale(wid), context)
        assert refusal['code'] == 'APPROVAL_REQUIRED'
        pid = refusal['item_id']
        h.store.finish_run(context, h.run, dict(status='completed', terminal_reason='approval_required'))
    monkeypatch.setenv('RAIL_WORKSPACE_DATABASE_URL', database_url)
    store = Store(database_url, database_url, **{k: h.context[k] for k in ('workspace_id', 'user_id')})
    headers = {'origin': 'http://testserver'}
    with TestClient(create_app(store, origin='http://testserver')) as client:
        proposal = client.get('/api/reports/' + boot['report_id'] + '/approvals').json()['items'][0]
        refusal = client.post('/api/approvals/' + pid + '/execute', headers=headers)
        assert refusal.status_code == 409 and refusal.json()['code'] == 'APPROVAL_REQUIRED'
        decision = dict(decision='accepted', preview_sha256=proposal['preview']['sha256'])
        path = '/api/approvals/' + pid + '/decision'
        assert client.post(path, json=decision).status_code == 403
        assert client.post(path, json=decision | {'context': {}}, headers=headers).status_code == 400
        accepted = client.post(path, json=decision, headers=headers)
        assert accepted.status_code == 200, accepted.text
        assert accepted.json()['widget']['version'] == 2
        assert client.post(path, json=decision, headers=headers).json() == accepted.json()
        snapshot = client.get('/api/reports/' + boot['report_id']).json()
        assert snapshot['widgets'][0]['version'] == 2
        record = client.get('/api/reports/' + boot['report_id'] + '/approvals').json()['items'][0]
        assert record['applied_at'] and record['decided_by'] == h.context['user_id']
        # A subsequent render may draft a chart, but may not add it to saved work.
        from railway_engine.db.serving import ServingStore
        with psycopg.connect(database_url, autocommit=True) as db:
            h.conn, h.store = db, ServingStore(db)
            context = h.ctx(None, resume=True)
            additions = WorkspaceTools(WidgetVersions(db))
            args = dict(handle=h.left, preset='table', title=None)
            proposed = additions.call('render_widget', args, context)
            assert proposed['code'] == 'APPROVAL_REQUIRED', proposed
            add_id = proposed['item_id']
            draft = h.store._call('serve.approval_read', h.context, add_id, False)
            assert draft['request']['tool'] == 'report_add_widget'
            assert h.store._call('serve.approval_unpublished', h.context, draft['widget_id'])
            h.store.finish_run(context, h.run, dict(status='completed', terminal_reason='approval_required'))
        assert client.get('/api/reports/' + boot['report_id']).json()['widgets'] == snapshot['widgets']
        refused = client.post('/api/approvals/' + add_id + '/execute', headers=headers)
        assert refused.status_code == 409
        reject = client.post('/api/approvals/' + add_id + '/decision', headers=headers,
            json=dict(decision='rejected', preview_sha256=draft['preview']['sha256']))
        assert reject.status_code == 200
        assert client.get('/api/reports/' + boot['report_id']).json()['widgets'] == snapshot['widgets']
        with psycopg.connect(database_url, autocommit=True) as db:
            h.conn, h.store = db, ServingStore(db)
            context = h.ctx(None, resume=True)
            proposed = WorkspaceTools(WidgetVersions(db)).call('render_widget', args, context)
            assert proposed['code'] == 'APPROVAL_REQUIRED'
            draft = h.store._call('serve.approval_read', h.context, proposed['item_id'], False)
            h.store.finish_run(context, h.run, dict(status='completed', terminal_reason='approval_required'))
        accepted_addition = client.post('/api/approvals/' + draft['id'] + '/decision', headers=headers,
            json=dict(decision='accepted', preview_sha256=draft['preview']['sha256']))
        assert accepted_addition.status_code == 200, accepted_addition.text
        assert accepted_addition.json()['widget']['version'] == 1
        after = client.get('/api/reports/' + boot['report_id']).json()
        assert len(after['widgets']) == 2
        assert next(w for w in after['widgets'] if w['widget_id'] == wid)['version'] == 2
