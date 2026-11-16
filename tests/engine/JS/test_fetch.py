import importlib.util
from dataclasses import asdict
from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from railway_engine.jobs import Jobs


def test_canonical_handoff_has_all_required_fields(identity):
    assert importlib.util.find_spec('railway_engine.acquisition.gateway.handoff'), 'missing canonical continuation composer'
    from railway_engine.acquisition.gateway.handoff import document_handoff
    from railway_engine.documents.parse.contracts import validate
    ctx = SimpleNamespace(request=identity, claim=SimpleNamespace(run={'priority':100}))
    payload = {'item':{'url':'https://example.org/test.pdf'}, 'pages':[1]}
    row = dict(media_type='application/pdf',captured_at=datetime.now(UTC),retention='original_bytes',display='full',rights_case='R0')
    result = document_handoff(ctx,payload,'a'*64,row,'on_request')
    validate('handoff',result)
    assert result['pages'] == [1] and result['captured_at'].endswith('Z')
    assert result['context']['user_id'] == str(identity.user_id)
    assert document_handoff(ctx,payload,'a'*64,row,'scheduled')['trigger'] == 'batch'


def test_fetch_host_least_privilege(jobs, login, identity):
    from railway_engine.acquisition.requests import FetchService
    from psycopg.types.json import Jsonb
    scoped = Jobs(login('rail_fetch_host'))
    from railway_engine.jobs.bootstrap import setup
    setup(jobs)
    with jobs.connection() as db:
        source=db.execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'JS synthetic','document') RETURNING id", (uuid4().hex,)).fetchone()['id']
        link=db.execute("INSERT INTO acq.link_ref(url,host,origin,locator) VALUES ('https://public.example/doc.pdf','public.example','registry_candidate',%s) RETURNING link_id", (Jsonb({'source_id':str(source)}),)).fetchone()['link_id']
    api=FetchService(scoped,runner_verified=True,resolver=lambda h,p:['93.184.216.34'])
    response=api.request_fetch(link,'read_page',context=identity,page_hint=1)
    assert response['status']=='accepted'
    assert api.fetch_status(response['request_id'],context=identity)['status']=='queued'
    foreign=identity.__class__(uuid4(),uuid4(),identity.user_id)
    assert api.fetch_status(response['request_id'],context=foreign)['status']=='refused'
    jobs.cancel(UUID(response['root_run_id']), context=identity.__class__(identity.workspace_id,uuid4(),identity.user_id))


def test_unknown_and_private_links_never_queue(jobs, identity):
    from railway_engine.acquisition.requests import FetchService
    api=FetchService(jobs,runner_verified=True,resolver=lambda h,p:['127.0.0.1'])
    assert api.request_fetch(uuid4(),'read_page',context=identity)['refusal_code']=='NOT_A_KNOWN_REFERENCE'
    with jobs.connection() as db:
        link=db.execute("INSERT INTO acq.link_ref(url,host,origin) VALUES ('http://private.example/x','private.example','registry_candidate') RETURNING link_id").fetchone()['link_id']
    assert api.request_fetch(link,'read_page',context=identity)['status']=='refused'
    with jobs.connection() as db:
        assert db.execute('SELECT count(*) AS n FROM ops.run WHERE workspace_id=%s', (identity.workspace_id,)).fetchone()['n']==0


def test_image_continuation_uses_image_owner_payload():
    from railway_engine.acquisition.gateway import handoff
    from railway_engine.jobs.bootstrap import manifests
    from jsonschema import validate
    assert hasattr(handoff,'continuation_payload'), 'image and parse ports require distinct payloads'
    payload=handoff.continuation_payload('doc.page_images@1',{'artifact_sha256':'a'*64})
    schema=next(m['payload_schema'] for m in manifests() if m['processor_key']=='doc.page_images@1')
    validate(payload,schema)
    assert payload['artifact_sha']=='a'*64


def test_fetch_role_has_presence_check_without_passage_text(jobs, login):
    import psycopg
    with Jobs(login('rail_fetch_host')).connection() as db:
        assert db.execute('SELECT doc.has_readable_passages(%s,%s) AS ready', (uuid4(),uuid4())).fetchone()['ready'] is False
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            db.execute('SELECT text FROM doc.passage')
