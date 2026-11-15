"""Exercise DB relationships with synthetic foundation records."""
from uuid import uuid4

import psycopg
import pytest


def seed(db):
    db.execute("""INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,max_attempts,
        backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,cost_class,
        concurrency_cap,network,event_fields,handler,test_ref)
        VALUES ('test.db@1','doc_writer','cpu','scheduled','scheduled',1,'{}',60,10,'test:{id}',
        '{"type":"object","additionalProperties":false}',
        '{"type":"object","additionalProperties":false}',
        'none',1,'none','{}','test:synthetic','db/tests/DB')""")
    source = db.execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES ('db-synthetic','Synthetic fixture','document') RETURNING id").fetchone()[0]
    dataset = db.execute("INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain) VALUES (%s,'synthetic','fixture','Synthetic fixture','documents') RETURNING id",(source,)).fetchone()[0]
    edition = db.execute("INSERT INTO core.edition(dataset_id,edition_key,captured_at,captured_basis,scope,completeness) VALUES (%s,'fixture','2026-11-14Z','import_time','{}','unknown') RETURNING id",(dataset,)).fetchone()[0]
    readings = []
    for role in ('primary','shadow'):
        readings.append(db.execute("INSERT INTO core.reading(edition_id,processor_key,processor_version,config_digest,role,status,reason,published_at) VALUES (%s,'test.db@1','1',%s,%s,'published','initial','2026-11-15Z') RETURNING id",(edition,'b'*64,role)).fetchone()[0])
    reading,shadow = readings
    sha = 'a'*64
    db.execute("INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,durability) VALUES (%s,0,'text/plain',%s,'document_original','original')",(sha,'sha256/aa/aa/'+sha))
    evidence = db.execute("INSERT INTO raw.evidence(artifact_sha,selector_type,selector,selector_digest,retention,display,strength) VALUES (%s,'text_span','{}',%s,'original_bytes','full','native_verified') RETURNING id",(sha,'b'*64)).fetchone()[0]
    doc = db.execute("INSERT INTO doc.document(edition_id,artifact_sha,doc_type) VALUES (%s,%s,'audit_report') RETURNING id",(edition,sha)).fetchone()[0]
    for rid in (reading,shadow):
        db.execute("INSERT INTO doc.parse_run(reading_id,pipeline_version,status) VALUES (%s,'synthetic@1','text_ready')",(rid,))
    return {'dataset':dataset, 'edition':edition, 'reading':reading, 'shadow':shadow, 'evidence':evidence, 'document':doc}


def record(db, seed, kind):
    return db.execute("INSERT INTO core.record(kind,lineage_key,reading_id,evidence_id,known_from,known_from_basis,recorded_at,state) VALUES (%s,%s,%s,%s,'2026-11-14Z','import_time','2026-11-15Z','present') RETURNING id",(kind,str(uuid4()),seed['reading'],seed['evidence'])).fetchone()[0]


def passage(db, seed, ordinal, shadow=False):
    return db.execute("INSERT INTO doc.passage(reading_id,document_id,ordinal,kind,text,strength,evidence_id) VALUES (%s,%s,%s,'paragraph','synthetic','native_verified',%s) RETURNING id",(seed['shadow'] if shadow else seed['reading'],seed['document'],ordinal,seed['evidence'])).fetchone()[0]


def test_chunk_relationships_and_shadow_storage(db):
    s = seed(db)
    p1,p2,ps = passage(db,s,0),passage(db,s,1),passage(db,s,0,True)
    chunk = db.execute("INSERT INTO doc.chunk(reading_id,ordinal,document_id,search_text,language,token_count) VALUES (%s,0,%s,'synthetic synthetic','en',2) RETURNING id",(s['reading'],s['document'])).fetchone()[0]
    db.execute('INSERT INTO doc.chunk_passage VALUES (%s,%s,0,0,9),(%s,%s,1,10,19)',(chunk,p1,chunk,p2))
    assert db.execute('SELECT count(*) FROM doc.chunk_passage WHERE chunk_id=%s',(chunk,)).fetchone() == (2,)
    with pytest.raises(psycopg.errors.CheckViolation,match='share reading'):
        with db.transaction():
            db.execute('INSERT INTO doc.chunk_passage VALUES (%s,%s,2,0,9)',(chunk,ps))
    table = db.execute("INSERT INTO doc.doc_table(reading_id,table_key,document_id,passage_id) VALUES (%s,'t',%s,%s) RETURNING id",(s['reading'],s['document'],p1)).fetchone()[0]
    for rid,name in [(s['reading'],'reader-a'),(s['shadow'],'reader-b')]:
        db.execute("INSERT INTO doc.reader_cell(reading_id,table_id,r,c,reader,text,value_norm) VALUES (%s,%s,0,0,%s,'42',42)",(rid,table,name))
    # Frozen primary-only eligibility predicate, not S's future serving implementation.
    assert db.execute("SELECT c.reader FROM doc.reader_cell c JOIN core.reading r ON r.id=c.reading_id WHERE r.role='primary' AND r.status='published'").fetchall() == [('reader-a',)]


def test_observation_membership_matches_series_and_period(db):
    s = seed(db)
    sid = db.execute("INSERT INTO stats.series(dataset_id,series_key,dimensions,unit_code) VALUES (%s,'A.TEST','{\"freq\":\"A\"}','TEST') RETURNING id",(s['dataset'],)).fetchone()[0]
    rid = record(db,s,'observation')
    db.execute("INSERT INTO stats.observation(id,series_id,period_key,valid_period,value_num,value_status,content_digest) VALUES (%s,%s,'2023','[2023-01-01,2024-01-01)',42,'observed',%s)",(rid,sid,'b'*64))
    db.execute("INSERT INTO stats.edition_observation VALUES (%s,%s,'2023',%s,'present',%s)",(s['reading'],sid,rid,s['evidence']))
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with db.transaction():
            db.execute("INSERT INTO stats.edition_observation VALUES (%s,%s,'2022',%s,'present',%s)",(s['reading'],sid,rid,s['evidence']))
    db.execute("INSERT INTO stats.edition_observation VALUES (%s,%s,'2022',NULL,'absent',%s)",(s['reading'],sid,s['evidence']))


def test_link_status_time_and_reversal(db):
    s = seed(db)
    a,subject,obj = [record(db,s,k) for k in ['assertion','entity','entity']]
    db.execute("INSERT INTO fact.assertion(id,subject_id,predicate,object_id,basis,method) VALUES (%s,%s,'funds',%s,'declared','synthetic')",(a,subject,obj))
    db.execute("INSERT INTO review.item_kind(key,label_space,payload_schema,apply_action) VALUES ('match.funding_funds_project',ARRAY['accept','reject'],'{}','write_link')")
    item = db.execute("INSERT INTO review.item(kind,subject_record_id,payload,payload_sha256,origin) VALUES ('match.funding_funds_project',%s,'{}',%s,'owner') RETURNING id",(a,'a'*64)).fetchone()[0]
    person = db.execute("INSERT INTO app.user_account(display_name,platform_role) VALUES ('Synthetic reviewer','reviewer') RETURNING id").fetchone()[0]
    accepted = db.execute("INSERT INTO review.decision(item_id,basis,label,decided_by_user_id,effect_record_id,decided_at) VALUES (%s,'human','accept',%s,%s,'2026-11-15 10:00Z') RETURNING id",(item,person,a)).fetchone()[0]
    db.execute("INSERT INTO review.decision(item_id,basis,label,decided_by_user_id,effect_record_id,reverses_decision_id,decided_at) VALUES (%s,'reversal','reject',%s,%s,%s,'2026-11-15 11:00Z')",(item,person,a,accepted))
    for at,expected in [('09:59:59','undecided'),('10:00','human_accepted'),('11:00','rejected')]:
        assert db.execute('SELECT status FROM fact.link_status_at(%s) WHERE assertion_id=%s',(f'2026-11-15 {at}Z',a)).fetchone() == (expected,)
    assert db.execute('SELECT count(*) FROM fact.assertion').fetchone() == (1,)


def test_off_policy_cannot_decide(db):
    db.execute("INSERT INTO review.item_kind(key,label_space,payload_schema,apply_action,allow_auto_accept) VALUES ('test.off',ARRAY['accept','reject'],'{}','write_link',true)")
    item = db.execute("INSERT INTO review.item(kind,payload,payload_sha256,origin) VALUES ('test.off','{}',%s,'owner') RETURNING id",('a'*64,)).fetchone()[0]
    policy,status = db.execute("INSERT INTO review.policy_version(policy_key,version,scope) VALUES ('test',1,'test.off') RETURNING id,status").fetchone()
    assert status == 'off'
    with pytest.raises(psycopg.errors.CheckViolation,match='on policy'):
        with db.transaction():
            db.execute("INSERT INTO review.decision(item_id,basis,label,policy_version_id) VALUES (%s,'auto_accept','accept',%s)",(item,policy))


@pytest.mark.parametrize('box', [[0,0,1],[],[0,0,2,1],[1,0,0,1],[0,0,None,1]])
def test_invalid_normalised_box(db,box):
    assert db.execute('SELECT doc.valid_box(%s::numeric[],true)',(box,)).fetchone() == (False,)


def test_catalogue_versions_coexist(db):
    for version,status in [(1,'proposed'),(2,'accepted'),(3,'retired')]:
        db.execute("INSERT INTO catalog.term(term,language,target_kind,target_key,origin,version,status) VALUES ('synthetic','en','metric','test','curated',%s,%s)",(version,status))
    assert db.execute("SELECT count(*) FROM catalog.term WHERE term='synthetic'").fetchone() == (3,)
    with pytest.raises(psycopg.errors.UniqueViolation):
        with db.transaction():
            db.execute("INSERT INTO catalog.term(term,language,target_kind,target_key,origin,version) VALUES ('SYNTHETIC','en','metric','test','curated',3)")


def test_builtin_keyword_index_and_vector_dimensions(db):
    s = seed(db)
    chunk = db.execute("INSERT INTO doc.chunk(reading_id,ordinal,document_id,search_text,language,search_cfg,token_count) VALUES (%s,0,%s,'Railways carrying passengers','en','english',3) RETURNING id",(s['reading'],s['document'])).fetchone()[0]
    assert db.execute("SELECT lex @@ plainto_tsquery('english','passenger') FROM doc.chunk WHERE id=%s",(chunk,)).fetchone() == (True,)
    index = db.execute("SELECT indexdef FROM pg_indexes WHERE schemaname='doc' AND indexname='chunk_lex'").fetchone()[0]
    assert 'USING gin (lex)' in index
    with pytest.raises(psycopg.errors.CheckViolation):
        with db.transaction():
            db.execute("INSERT INTO doc.chunk_embedding(chunk_id,model,model_revision,dimension,input_digest,vec,state) VALUES (%s,'synthetic','1',3,%s,'[1,2]','ready')",(chunk,'a'*64))
    db.execute("INSERT INTO doc.chunk_embedding(chunk_id,model,model_revision,dimension,input_digest,vec,state) VALUES (%s,'synthetic','1',2,%s,'[1,2]','ready')",(chunk,'a'*64))


def test_real_provider_typed_key_rejects_mismatched_kind(db):
    s = seed(db)
    wrong = record(db,s,'claim')
    sid = db.execute("INSERT INTO stats.series(dataset_id,series_key,dimensions,unit_code) VALUES (%s,'A.TEST','{\"freq\":\"A\"}','TEST') RETURNING id",(s['dataset'],)).fetchone()[0]
    with pytest.raises(psycopg.errors.ForeignKeyViolation):
        with db.transaction():
            db.execute("INSERT INTO stats.observation(id,series_id,period_key,valid_period,value_num,value_status,content_digest) VALUES (%s,%s,'2023','[2023-01-01,2024-01-01)',42,'observed',%s)",(wrong,sid,'b'*64))


def test_keyword_indexes_follow_foundation_probe(db):
    probe = db.execute("SELECT obj_description(oid,'pg_extension')::jsonb FROM pg_extension WHERE extname='vector'").fetchone()[0]
    if probe['keyword_engine'] == 'bm25':
        for language in ['english','german','hungarian','simple']:
            row = db.execute("SELECT indexdef FROM pg_indexes WHERE schemaname='doc' AND indexname=%s",('chunk_bm25_'+language,)).fetchone()
            assert row and 'USING bm25' in row[0]
    else:
        assert probe['keyword_engine'] == 'builtin'
        assert db.execute("SELECT count(*) FROM pg_indexes WHERE schemaname='doc' AND indexname='chunk_lex'").fetchone() == (1,)
