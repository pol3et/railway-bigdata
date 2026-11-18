"""Mounted path against registered evpub families, real task and result storage."""
import asyncio
from datetime import UTC, datetime, timedelta
import time
from uuid import uuid4

import pytest
from tests.engine.EP.conftest import database, db, store, inputs, document
from tests.engine.EP.test_families import FixedEmbedder
from tests.engine.EP.test_snapshot import context
from railway_engine.documents.publication.indexing import GenerationIndexer
from railway_engine.tools.evidence.snapshot import freeze, load
from railway_engine.tools.evidence.service import EvidenceTools
from railway_engine.db.serving import ServingStore


@pytest.fixture
def active(document, db):
    first = document.publish('overrun')
    head = document.advance({k: first[k] for k in ('passages', 'tables')})
    families = document.manifest(head)['families']
    GenerationIndexer(db, document.inputs.store, embedder=FixedEmbedder()).index_generation(
        document.id, families['passages'], families['tables'],
        dict(embedding_model=FixedEmbedder.model, model_revision=FixedEmbedder.revision, keyword_engine='builtin'))
    c = context(db)
    c.update({k:c[k].replace('+00:00','Z') for k in ('source_asof','system_asof')})
    c.update(turn_id=c['task_id'], tool_call_id=None, base_version=None, task=None)
    call = ServingStore(db).record_tool_call(c, dict(seq=1, attempt_no=1, mcp_server='rail-evidence',
        tool_name='snapshot', contract_version='1', args={}, allowed=True, status='ok'))
    c['tool_call_id'] = call['id']
    db.commit()
    expiry = (datetime.now(UTC)+timedelta(minutes=2)).isoformat()
    handle = freeze(db, c, expires_at=expiry)
    c['idempotency_key']=str(uuid4())
    return document, first, c, handle, expiry


def test_registered_search_read_quote_and_widget(active, db, search_args):
    from railway_engine.tools.evidence.quotes import resolve_quote
    from railway_engine.tools.workspace.service import WorkspaceTools
    from railway_engine.widgets.versions import WidgetVersions
    doc, first, c, handle, expiry = active
    tools = EvidenceTools(db, manifest_handle=handle, expires_at=expiry)
    found = tools.call('docs_search', search_args | dict(query='railway', document_id=doc.id), c)
    assert found['ok'], found
    assert {h['passage_id'] for h in found['data']['hits']} == set(first['ids'])
    assert set(tools.facts(c, found['handle'])['rows'][0]['keys']) == {'document_id','evidence_id','page'}
    hit = found['data']['hits'][0]
    c['idempotency_key']=str(uuid4())
    read = tools.call('docs_read', dict(passage_id=hit['passage_id'], document_id=None, page=None, offset=0, max_chars=1500), c)
    assert read['ok'], read
    window = read['data']
    assert resolve_quote(db,c,handle,hit['passage_id'],0,window['end'],read_handles=[read['handle']])['text'] == window['text']
    metadata = tools.metadata(c, read)
    assert metadata['railway/sources'][0]['locator'] == window['locator']
    widget = WorkspaceTools(WidgetVersions(db), manifest_handle=handle, expires_at=expiry).call(
        'render_widget', dict(handle=read['handle'], preset='table', title=None), c | dict(idempotency_key=str(uuid4())))
    assert widget['ok'], widget
    assert widget['data']['preset'] == 'table'
    old = read['data']
    replacement = doc.publish('replacement')
    doc.advance({'passages': replacement['passages']}, head := db.execute(
        'SELECT generation_manifest_sha FROM doc.document WHERE id=%s',(doc.id,)).fetchone()[0])
    c['idempotency_key']=str(uuid4())
    assert tools.call('docs_read', dict(passage_id=hit['passage_id'], document_id=None, page=None, offset=0, max_chars=1500), c)['data'] == old


@pytest.mark.parametrize('selected',[False,True])
def test_document_route_uses_model_or_explicit_document_token(window, stored, hit, draft, search_args,selected):
    from tests.engine.DT.test_runtime import Ports
    from railway_engine.runtime.loop.service import Loop
    async def invoke():
        p = Ports(window,stored,hit,draft,search_args,'normal')
        from tests.engine.RL.routing_support import routed_ports
        routed_ports(p,'document-question')
        ids = {k:str(uuid4()) for k in ('workspace_id','user_id','conversation_id','agent_run_id','task_id')}
        c = dict(**ids,turn_id=ids['task_id'],tool_call_id=None,idempotency_key='route',origin='chat',
                 source_asof='2026-11-17T00:00:00Z',system_asof='2026-11-17T00:00:00Z',base_version=None,task=None)
        request = dict(conversation_id=c['conversation_id'],client_request_id=str(uuid4()),
            message=dict(id=str(uuid4()),text='What does the audit report say about cost overruns?'),selection=[],answer_to=None,report_id=None)
        if selected:request.update(message=dict(id=str(uuid4()),text='document:'+window['document_id']),answer_to=str(uuid4()))
        events=[e async for e in Loop(p).run(c['workspace_id'],c['conversation_id'],request,context=c,cancel=asyncio.Event(),deadline=time.monotonic()+30)]
        assert len(p.route_calls)==int(not selected)
        return events
    events=asyncio.run(invoke())
    assert events[-1]['data']['status']=='completed',events
    assert next(e['data'] for e in events if e['type']=='data-answer')['answer_type']=='passage'
