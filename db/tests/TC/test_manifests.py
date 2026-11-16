"""Immutable task identity fence and capability regressions (U14, K8)."""
from copy import deepcopy
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb
from railway_engine.db.serving import ServingStore
from .test_occurrences import publish


def context(db, conversation_id=None):
    now = db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat()
    c = dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
             user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]),
             source_asof=now, system_asof=now, idempotency_key=str(uuid4()), origin='chat')
    store = ServingStore(db)
    c['conversation_id'] = conversation_id or str(store.create_conversation(c, 'Synthetic TC'))
    c['task_id'] = str(uuid4())
    message = store.append_user_message(c, dict(role='user', parts=[], client_request_id=str(uuid4())))
    c['agent_run_id'] = store.start_run(c, dict(trigger_message_id=message['id'], client_request_id=str(uuid4()),
        model_profile='synthetic', prompt_profile='evidence', budget_profile='standard',
        prompt_manifest_version='1', runtime_version='test'))['id']
    return c


def candidates(db, family, c):
    return db.execute('SELECT agent_v.manifest_candidates(%s,%s,%s)',
                      (family,c['source_asof'],c['system_asof'])).fetchone()[0]


def body(db, c):
    b = dict(version=2, source_asof=c['source_asof'], system_asof=c['system_asof'],
             catalogue={}, readings=[], captures=[], decisions=[], representations={}, selected_results=[])
    for family in ['catalogue','statistics','records','documents','decisions']:
        for key,value in candidates(db,family,c).items():
            if isinstance(value, dict):
                for k,v in value.items():
                    b[key].setdefault(k,[]).extend(x for x in v if x not in b[key].get(k,[]))
            else:
                b[key].extend(x for x in value if x not in b[key])
    return b


def register(db,c,b):
    return db.execute('SELECT serve.register_manifest(%s,%s)', (Jsonb(c),Jsonb(b))).fetchone()[0]


def rows(db,c,sha,family,ids):
    return db.execute('SELECT agent_v.manifest_rows(%s,%s,%s,%s::uuid[])',
                      (Jsonb(c),sha,family,ids)).fetchone()[0]


def payload(sha=None):
    p = dict(kind='analysis', normalised_args={}, source_time_basis='captured', engine_version='TC-test',
             status='success', output=[], row_count=0)
    if sha is not None:
        p['evidence_manifest_sha'] = sha
    return p


def document(f, day='2026-01-01'):
    e, ev, sha = f.edition(day)
    rd = f.reading(e)
    doc, p, chunk = [str(uuid4()) for _ in range(3)]
    text = 'A 🚆 railway audit: cafe\u0301.'
    f.publish(rd, documents=[dict(id=doc,edition_id=str(e),artifact_sha=sha,doc_type='audit_report',title='Synthetic audit')],
      parse_runs=[dict(pipeline_version='test',status='published')],
      passages=[dict(id=p,document_id=doc,ordinal=0,kind='paragraph',text=text,text_unaccented=text,
                    strength='native_verified',evidence_id=str(ev))])
    append_search_generation(f,doc,str(rd),dict(
        chunks=[dict(id=chunk,document_id=doc,ordinal=0,search_text=text,language='en',token_count=6)],
        chunk_passages=[dict(chunk_id=chunk,passage_id=p,ordinal=0,char_start=0,char_end=len(text))]))
    return dict(reading_id=str(rd), document_id=doc, passage_id=p, chunk_id=chunk, evidence_id=str(ev), text=text)


def test_u14_manifest_identity_is_immutable_and_scoped(db, f):
    publish(f,'2026-01-01')
    c=context(db); b=body(db,c); sha=register(db,c,b)
    assert len(sha)==64
    assert register(db,c,b)==sha
    changed=deepcopy(b); changed['readings']=[]
    with pytest.raises(psycopg.Error), db.transaction():
        register(db,c,changed)
    foreign=context(db)
    for bad in [foreign, c | {'task_id':str(uuid4())}, c | {'workspace_id':str(uuid4())}]:
        with pytest.raises(psycopg.Error), db.transaction():
            rows(db,bad,sha,'records',[])
    with pytest.raises(psycopg.Error), db.transaction():
        rows(db,c,'0'*64,'records',[])
    with pytest.raises(psycopg.Error), db.transaction():
        db.execute('UPDATE serve.evidence_manifest SET body=%s', (Jsonb(b),))


def test_manifest_denies_late_rows_even_with_earlier_source_time(db, f):
    old=document(f); c=context(db); b=body(db,c); sha=register(db,c,b)
    late=document(f,'2026-01-02')
    assert rows(db,c,sha,'passages',[old['passage_id']])[0]['text']==old['text']
    assert rows(db,c,sha,'passages',[late['passage_id']])==[]
    assert rows(db,c,sha,'chunks',[late['chunk_id']])==[]
    with pytest.raises(psycopg.Error), db.transaction():
        rows(db,c,sha,'passages',[old['passage_id']]*257)
    forged=deepcopy(b); forged['representations']['passages'].append(late['passage_id'])
    with pytest.raises(psycopg.Error), db.transaction():
        register(db,c,forged)


def test_u14_family_capabilities(db, f):
    c=context(db); sha=register(db,c,body(db,c))
    with db.transaction():
        db.execute('SET LOCAL ROLE rail_stats_reader')
        assert candidates(db,'statistics',c)['captures']==[]
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            candidates(db,'documents',c)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            rows(db,c,sha,'passages',[])
    with db.transaction():
        db.execute('SET LOCAL ROLE rail_document_reader')
        assert rows(db,c,sha,'passages',[])==[]
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            register(db,c,body(db,c))
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute('SELECT * FROM doc.passage')


def test_result_lineage_requires_own_manifest(db, f):
    publish(f,'2026-01-01'); c=context(db); b=body(db,c); sha=register(db,c,b)
    store=ServingStore(db)
    with pytest.raises(psycopg.Error), db.transaction():
        store.save_result(c,payload(),[])
    h=store.save_result(c,payload(sha),[])['handle']
    assert store.read_result(c,h)['evidence_manifest_sha']==sha
    publish(f,'2026-02-01','98')
    late=str(f.at()[0][0])
    with pytest.raises(psycopg.Error), db.transaction():
        store.save_result(c|{'idempotency_key':str(uuid4())},payload(sha),
            [dict(output_row_key='x',output_column='value',input_record_id=late,role='value')])
    assert store.read_result(c,h)['data']==[]


def test_search_uses_only_pinned_chunks_and_embedding_keys(db,f):
    old=document(f); c=context(db); sha=register(db,c,body(db,c))
    late=document(f,'2026-01-02')
    result=db.execute('SELECT agent_v.manifest_search(%s,%s,%s)',
        (Jsonb(c),sha,Jsonb({'query':'railway','limit':20}))).fetchone()[0]
    assert result['keyword']==[old['chunk_id']]
    assert late['chunk_id'] not in result['merged']
    assert result['documents_considered']==1


def test_manifest_document_requires_reading_closure(db,f):
    document(f); c=context(db); b=body(db,c); b['readings']=[]
    with pytest.raises(psycopg.Error), db.transaction():
        register(db,c,b)


def test_empty_bounds_and_canonical_order(db,f):
    c=context(db); b=body(db,c)
    # Arrays are sets of identities; their order cannot change the digest.
    sha=register(db,c,b)
    b['catalogue']['metrics'].reverse()
    assert register(db,c,b)==sha
    for change in [dict(readings=[str(uuid4())]*100001), dict(selected_results=['x'*8388609])]:
        with pytest.raises(psycopg.Error), db.transaction():
            register(db,c,b|change)
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest WHERE task_id=%s',(c['task_id'],)).fetchone()[0]==1


def test_late_search_enrichment_is_not_adopted(db,f):
    old=document(f); c=context(db); sha=register(db,c,body(db,c)); late=str(uuid4())
    append_search_generation(f,old['document_id'],old['reading_id'],dict(
        chunks=[dict(id=late,document_id=old['document_id'],ordinal=1,search_text='railway',language='en',token_count=1)],
        chunk_passages=[dict(chunk_id=late,passage_id=old['passage_id'],ordinal=0,char_start=0,char_end=7)],
        chunk_embeddings=[dict(chunk_id=old['chunk_id'],model='synthetic',model_revision='1',dimension=3,
                               input_digest='0'*64,vec='[1,0,0]',state='ready')]))
    args=(Jsonb(c),sha,Jsonb({'query':'railway'}),Jsonb({'model':'synthetic','revision':'1','values':[1,0,0]}))
    result=db.execute('SELECT agent_v.manifest_search(%s,%s,%s,%s)',args).fetchone()[0]
    assert result['keyword']==[old['chunk_id']]
    assert result['vector']==[]
    c2=context(db); sha2=register(db,c2,body(db,c2))
    result=db.execute('SELECT agent_v.manifest_search(%s,%s,%s,%s)',(Jsonb(c2),sha2,*args[2:])).fetchone()[0]
    assert result['vector']==[old['chunk_id']]
    assert set(result['keyword'])=={old['chunk_id'],late}


def test_registration_rolls_back_on_finished_run(db):
    c=context(db); b=body(db,c)
    ServingStore(db).finish_run(c,c['agent_run_id'],{'status':'failed'})
    with pytest.raises(psycopg.Error), db.transaction():
        register(db,c,b)
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0]==0


def test_direct_control_keeps_source_manifest(db,f):
    publish(f,'2026-01-01');c=context(db);sha=register(db,c,body(db,c));store=ServingStore(db)
    source=store.save_result(c,payload(sha),[])
    control=c|dict(agent_run_id=None,task_id=None,tool_call_id=None,turn_id=None,origin='control',idempotency_key=str(uuid4()))
    p=payload(sha)|{'refreshed_from_id':source['id']}
    result=store.save_result(control,p,[])
    assert store.read_result(control,result['handle'])['evidence_manifest_sha']==sha
    with pytest.raises(psycopg.Error), db.transaction():
        store.save_result(control|{'idempotency_key':str(uuid4())},payload(sha),[])


def test_selected_result_must_include_its_manifest_closure(db,f):
    publish(f,'2026-01-01');c=context(db);b=body(db,c);sha=register(db,c,b)
    source=ServingStore(db).save_result(c,payload(sha),[])
    publish(f,'2026-02-01','98');c2=context(db,c['conversation_id']);new=body(db,c2)
    new['selected_results']=[dict(result_id=source['id'],manifest_sha=sha,widget_ref=None)]
    with pytest.raises(psycopg.Error), db.transaction():
        register(db,c2,new)
    for key in ['readings','captures','decisions']:
        new[key].extend(x for x in b[key] if x not in new[key])
    for key in ['catalogue','representations']:
        for sub,values in b[key].items():
            new[key][sub].extend(x for x in values if x not in new[key][sub])
    assert register(db,c2,new)


def test_identical_corpus_digest_does_not_merge_task_ownership(db):
    c=context(db); b=body(db,c); sha=register(db,c,b)
    c2=context(db,c['conversation_id'])|{k:c[k] for k in ['source_asof','system_asof']}
    assert register(db,c2,b)==sha
    for ctx in [c,c2]:
        h=ServingStore(db).save_result(ctx,payload(sha),[])['handle']
        assert ServingStore(db).read_result(ctx,h)['agent_run_id']==ctx['agent_run_id']
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0]==2


def test_runtime_roles_only_get_public_fence_functions(db,f):
    c=context(db); b=body(db,c)
    with db.transaction():
        db.execute('SET LOCAL ROLE rail_result_writer')
        sha=register(db,c,b)
        assert ServingStore(db).save_result(c,payload(sha),[])['handle'].startswith('h_')
        for sql in ['SELECT * FROM serve.evidence_manifest','SELECT serve._manifest(%s,%s)',
                    "SELECT serve._manifest_candidates('documents',now(),now())"]:
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute(sql,(Jsonb(c),sha) if '%s' in sql else ())
    with db.transaction():
        db.execute('SET LOCAL ROLE acq_writer')
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute('SELECT core.bind_capture(%s,%s)',(uuid4(),uuid4()))

def append_search_generation(f, document_id, reading_id, rows):
    """Keep the original exact IDs while explicitly publishing the immutable index."""
    from railway_engine.documents.publication.families import FamilyPublisher
    from railway_engine.documents.publication.lineage import input_manifest, input_entry
    from railway_engine.db.time import CanonicalWriter

    f.bind_inputs()
    publisher = FamilyPublisher(f.db, f.input_store)
    head = f.scalar(
        "SELECT generation_manifest_sha FROM doc.document WHERE id=%s", (document_id,)
    )
    selected = publisher.load(head)["families"]
    prior = (
        publisher.load(selected["chunks_embeddings"])
        if selected["chunks_embeddings"]
        else None
    )
    source, data_sha, input_sha = f.db.execute(
        "SELECT d.source_id,fe.artifact_sha,r.input_manifest_sha FROM core.reading r JOIN core.edition e ON e.id=r.edition_id JOIN core.dataset d ON d.id=e.dataset_id JOIN raw.fetch fe ON fe.id=e.first_fetch_id WHERE r.id=%s",
        (reading_id,),
    ).fetchone()
    models = [
        dict(name=x["model"], revision=x["model_revision"])
        for x in rows.get("chunk_embeddings", [])
    ]
    body = input_manifest(
        [input_entry(data_sha, "data", "sha256:" + data_sha)],
        processor_key="doc.embed@1",
        processor_version="1",
        code_path=__file__,
        settings={"fixture": "TC-search"},
        pages=[],
        models=models,
        parents=[input_sha],
    )
    pin = publisher.manifests.put("input_manifest", body, source_id=source, run_id=None)
    generation = dict(
        version=1,
        document_id=document_id,
        family="chunks_embeddings",
        input_manifest_sha=pin,
        pages=[],
        members=(prior["members"] if prior else [])
        + [dict(kind="chunk", id=x["id"]) for x in rows.get("chunks", [])],
        embedding_keys=(prior["embedding_keys"] if prior else [])
        + [
            dict(
                chunk_id=x["chunk_id"],
                model=x["model"],
                model_revision=x["model_revision"],
            )
            for x in rows.get("chunk_embeddings", [])
        ],
        depends_on={k: selected[k] for k in ("passages", "tables")},
    )
    sha = publisher.manifests.put(
        "document_generation", generation, source_id=source, run_id=None
    )
    for row in rows.get("chunks", []):
        row["generation_sha"] = sha
    CanonicalWriter(f.db).append_search(reading_id, rows)
    publisher.publish(
        document_id, {"chunks_embeddings": generation}, expected_manifest_sha=head
    )
