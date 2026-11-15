import copy
import hashlib
import json
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

from conftest import MemoryStorage


@pytest.fixture
def publication(db,parser,handoff,hints,policy,pdf_bytes):
    from railway_engine.documents.parse import DocumentPublisher
    from railway_engine.db.time import CanonicalWriter
    source=db.execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic E','document') RETURNING id",(uuid4().hex,)).fetchone()[0]
    storage=MemoryStorage(pdf_bytes,db)
    sha=handoff['artifact_sha256']
    db.execute("INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,durability) VALUES (%s,%s,'application/pdf',%s,'document_original','original') ON CONFLICT DO NOTHING",(sha,len(pdf_bytes),f'sha256/{sha[:2]}/{sha[2:4]}/{sha}'))
    fetch=db.execute("INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at) VALUES (%s,'fixture',%s,'{}','manual','http','new_bytes',%s,%s) RETURNING id",(source,handoff['source_url'],sha,handoff['captured_at'])).fetchone()[0]
    dataset=db.execute("INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain) VALUES (%s,'fixture','1','Synthetic','documents') RETURNING id",(source,)).fetchone()[0]
    edition=CanonicalWriter(db).register_edition(dict(dataset_id=str(dataset),edition_key=sha,first_fetch_id=str(fetch),captured_basis='captured',completeness='partial',scope={}))
    db.execute("INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,max_attempts,backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,cost_class,concurrency_cap,network,event_fields,handler,test_ref) VALUES ('doc.parse@1','doc_writer','doc','doc','scheduled',2,'{}',120,10,'fixture','{}','{}','none',1,'none','{}','fixture:parse','E') ON CONFLICT DO NOTHING")
    draft=parser.parse_structure(sha,hints,policy)
    workspace=db.execute('SELECT id FROM app.workspace LIMIT 1').fetchone()[0]
    db.execute("INSERT INTO ops.run(id,processor_key,workspace_id,trigger,requested_by_kind,lane,queue_key,priority,idempotency_key,payload,max_attempts) VALUES (%s,'doc.parse@1',%s,'manual','system','doc','doc',50,%s,'{}',2)",(draft['parse']['job_id'],workspace,str(uuid4())))
    # Frozen D image manifest, synthetic registered bytes until provider integration.
    image_sha=storage.put(__import__('io').BytesIO(b'synthetic image'),dict(source_id=str(source),artifact_class='page_image',durability='regenerable',retention_class='regenerable',source_artifact_sha=sha,run_id=draft['parse']['job_id'],media_type='image/png'))['sha256']
    images=dict(artifact_sha=sha,renderer_version='fixture/1',pages=[dict(page_no=p['page_no'],width_pt=p['width_pt'],height_pt=p['height_pt'],rotation=p['rotation'],image_sha_thumb=image_sha,image_sha_view=image_sha) for p in draft['pages']])
    context=dict(edition_id=str(edition),processor_key='doc.parse@1',processor_version='1',config_digest='a'*64,role='primary',context=handoff['context'])
    tables=dict(tables=[],cells=[],evidence_selectors=[],checks=[],counts=dict(tables=0,cells=0,flags=0))
    publisher=DocumentPublisher(db,storage)
    return publisher,draft,images,tables,context,storage


def test_text_ready_publishes_atomically(publication,db):
    publisher,draft,images,tables,context,storage=publication
    # Host rolls back at the outer publication boundary: no visible document rows.
    with pytest.raises(RuntimeError), db.transaction():
        result=publisher.publish_document(draft,images,tables,context)
        assert result['status']=='text_ready'
        assert db.execute('SELECT count(*) FROM doc.passage').fetchone()[0]==len(draft['blocks'])
        raise RuntimeError('killed before commit')
    assert db.execute('SELECT count(*) FROM doc.parse_run').fetchone()[0]==0
    result=publisher.publish_document(draft,images,tables,context)
    assert result['status']=='text_ready'
    assert result['text_unavailable_pages']==[3]
    assert db.execute("SELECT count(*) FROM doc.passage WHERE text LIKE '%123.45%'").fetchone()[0]==2
    assert db.execute('SELECT count(*) FROM agent_v.passages').fetchone()[0]==len(draft['blocks'])
    model=json.loads(storage.data[result['doc_model_sha256']])
    assert model['pages'][0]['images']['view_sha256']==images['pages'][0]['image_sha_view']


def test_repeated_parse_no_second_effect(publication,db):
    publisher,draft,images,tables,context,storage=publication
    first=publisher.publish_document(draft,images,tables,context)
    before=(db.execute('SELECT count(*) FROM raw.evidence').fetchone()[0],len(storage.puts))
    second=publisher.publish_document(draft,images,tables,context)
    assert first==second
    assert db.execute('SELECT count(*) FROM doc.parse_run').fetchone()[0]==1
    assert before==(db.execute('SELECT count(*) FROM raw.evidence').fetchone()[0],len(storage.puts))


def test_killed_publication(publication,db,database):
    publisher,draft,images,tables,context,storage=publication
    # Fixture setup survives; the publication connection is then killed mid-transaction.
    db.commit()
    publisher.publish_document(draft,images,tables,context)
    with psycopg.connect(database,autocommit=True) as observer:
        assert observer.execute('SELECT count(*) FROM doc.passage').fetchone()[0]==0
        observer.execute('SELECT pg_terminate_backend(%s)',(db.info.backend_pid,))
    db.close()
    with psycopg.connect(database) as retry:
        from railway_engine.documents.parse import DocumentPublisher
        storage.connection=retry
        result=DocumentPublisher(retry,storage).publish_document(draft,images,tables,context)
        assert result['status']=='text_ready'
        assert retry.execute('SELECT count(*) FROM doc.parse_run').fetchone()[0]==1
        retry.rollback()


def test_image_manifest_cannot_cross_artifacts(publication,db):
    publisher,draft,images,tables,context,_=publication
    images['artifact_sha']='b'*64
    with pytest.raises(ValueError,match='artifact'):
        publisher.publish_document(draft,images,tables,context)
    assert db.execute('SELECT count(*) FROM doc.document').fetchone()[0]==0
