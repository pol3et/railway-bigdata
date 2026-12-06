from uuid import uuid4
from decimal import Decimal
import psycopg
import pytest
from psycopg.types.json import Jsonb


def statement(ev, value='100', key='cost', **extra):
    return dict(kind='statement',lineage_key=key,evidence_id=str(ev),data=dict(subject_label='Synthetic project',property_code='cost',statement_role='observation',value_type='number',value_num=value,**extra))


def test_entity_fact_writer_derives_envelope_and_preserves_money(f):
    e, ev, _ = f.edition()
    identity = str(uuid4())
    rows = [dict(id=identity,kind='entity',lineage_key='project',evidence_id=str(ev),data=dict(entity_type='project',origin_source_id=str(f.source),native_namespace='fixture',native_key='p1')),
            dict(kind='project',lineage_key='project-detail',evidence_id=str(ev),data=dict(entity_id=identity,country_codes=['AT'])),
            statement(ev),dict(kind='money_flow',lineage_key='payment',evidence_id=str(ev),data=dict(context_id=identity,kind='commitment',amount='12345678901234567890.01',amount_raw='12345678901234567890,01',currency='EUR',currency_source='publisher',price_basis='unknown',vat_basis='unknown',determination='reported',balance_role='total'))]
    r = f.reading(e)
    time = f.publish(r,records=rows)
    assert f.scalar('SELECT count(*) FROM core.records_at()') == 4
    assert f.scalar('SELECT amount FROM fact.money_flow') == Decimal('12345678901234567890.01')
    assert f.scalar('SELECT bool_and(recorded_at=%s) FROM core.record',(time,))
    assert f.scalar('SELECT bool_and(lineage_key LIKE %s) FROM core.record',(str(f.dataset)+':%',))


def test_json_transport_keeps_publication_atomic_and_exact(f, db):
    from psycopg.types.json import Json
    e, ev, _ = f.edition()
    reading = f.reading(e)
    rows = [statement(ev, '12345678901234567890.01'), statement(ev, key='bad', value_text='invalid')]
    payload = f.publication_rows(reading, records=rows)
    db.execute('SET LOCAL ROLE acq_writer')
    with pytest.raises(psycopg.errors.CheckViolation), db.transaction():
        db.execute('SELECT core.publish_reading_json(%s,%s)', (reading, Json(payload)))
    db.execute('RESET ROLE')
    assert f.scalar('SELECT count(*) FROM core.record') == 0
    assert f.scalar('SELECT status FROM core.reading WHERE id=%s', (reading,)) == 'running'
    db.execute('SET LOCAL ROLE acq_writer')
    result = db.execute('SELECT (core.publish_reading_json(%s,%s)).published_at',
                        (reading, Json(dict(payload, records=rows[:1])))).fetchone()[0]
    db.execute('RESET ROLE')
    assert f.scalar('SELECT value_num FROM fact.statement') == Decimal('12345678901234567890.01')
    assert f.scalar('SELECT recorded_at FROM core.record') == result


@pytest.mark.parametrize('payload', ['[]', '{"unknown": []}', '{"records": {}}'])
def test_json_transport_rejects_invalid_envelopes(f, db, payload):
    import json
    e, _ev, _ = f.edition()
    reading = f.reading(e)
    if payload.startswith('{'):
        payload = json.dumps(f.publication_rows(reading, **json.loads(payload)))
    with pytest.raises(psycopg.errors.InvalidParameterValue), db.transaction():
        db.execute('SELECT core.publish_reading_json(%s,%s::json)', (reading, payload))
    assert f.scalar('SELECT status FROM core.reading WHERE id=%s', (reading,)) == 'running'


def test_funding_record_business_kind_is_distinct_from_envelope(f, db):
    e, ev, _ = f.edition()
    identity = str(uuid4())
    rows = [dict(id=identity, kind='entity', lineage_key='grant', evidence_id=str(ev),
                 data=dict(entity_type='funding_record')),
            dict(kind='funding_record', lineage_key='grant-detail', evidence_id=str(ev),
                 data=dict(entity_id=identity, record_kind='grant', native_number='fixture-1'))]
    reading = f.reading(e)
    payload = f.publication_rows(reading, records=rows)
    db.execute('SET LOCAL ROLE acq_writer')
    db.execute('SELECT core.publish_reading(%s,%s)', (reading, Jsonb(payload)))
    db.execute('RESET ROLE')
    assert f.scalar('SELECT record_kind FROM entity.funding_record') == 'grant'
    assert f.scalar('SELECT kind FROM entity.funding_record') == 'funding_record'


@pytest.mark.parametrize('kind,field', [('statement', 'record_kind'),
                                     ('money_flow', 'record_kind'),
                                     ('funding_record', 'kind'),
                                     ('funding_record', 'id')])
def test_typed_record_cannot_override_discriminator(f, db, kind, field):
    e, ev, _ = f.edition()
    reading = f.reading(e)
    row = dict(kind=kind, lineage_key='bad-envelope', evidence_id=str(ev),
               data={field: 'forged'})
    with pytest.raises(psycopg.errors.InvalidParameterValue, match='override its envelope'), db.transaction():
        f.publish(reading, records=[row])
    assert f.scalar('SELECT count(*) FROM core.record') == 0


def test_nonstat_complete_scope_writes_tombstone(f):
    e, ev, _ = f.edition()
    f.publish(f.reading(e),records=[statement(ev),statement(ev,key='keep')])
    e2, ev2, _ = f.edition('2026-02-01',complete='complete_scoped',scope={'lineage_keys':['cost']})
    f.publish(f.reading(e2),scope_evidence_id=str(ev2))
    assert f.scalar('SELECT count(*) FROM core.records_at()') == 1
    assert f.scalar("SELECT count(*) FROM core.record WHERE state='withdrawn'") == 1
    assert f.scalar("SELECT count(*) FROM core.records_at('2026-01-15')") == 2


def test_records_reparse_and_publish_rollback(f,db):
    e, ev, _ = f.edition()
    t1 = f.publish(f.reading(e),records=[statement(ev)])
    r2 = f.reading(e,'2')
    with pytest.raises(psycopg.Error), db.transaction():
        f.publish(r2,records=[statement(ev,'98'),statement(ev,key='bad',value_text='invalid')])
    assert f.scalar('SELECT count(*) FROM fact.statement') == 1
    f.publish(r2,records=[statement(ev,'98')])
    assert f.scalar('SELECT s.value_num FROM core.records_at() r JOIN fact.statement s USING(id)') == 98
    assert f.scalar("SELECT s.value_num FROM core.records_at('infinity',%s) r JOIN fact.statement s USING(id)",(t1,)) == 100


def document_rows(e,ev,sha):
    document,passage,table = (str(uuid4()) for _ in range(3))
    return dict(documents=[dict(id=document,edition_id=str(e),artifact_sha=sha,doc_type='audit_report',display='full')],
                parse_runs=[dict(pipeline_version='fixture/1',status='text_ready')],
                pages=[dict(page_no=1,width_pt='100',height_pt='200',status='accepted',text_available=True)],
                passages=[dict(id=passage,document_id=document,ordinal=0,kind='paragraph',text='Synthetic cost 100.',page_no=1,evidence_id=str(ev),strength='native_verified')],
                tables=[dict(id=table,table_key='T1',document_id=document,passage_id=passage)],
                table_cells=[dict(table_id=table,r=0,c=0,text_raw='100,00',value_num='100.00',value_status='observed',strength='native_verified',evidence_id=str(ev))],
                records=[dict(kind='claim',lineage_key='claim',evidence_id=str(ev),data=dict(passage_id=passage,quote_exact='Synthetic cost 100.',quote_verified=True,modality='assertion',polarity='positive'))])


def test_document_writer_publishes_representations_and_claims_atomically(f,db):
    e, ev, sha = f.edition()
    r = f.reading(e)
    rows = document_rows(e,ev,sha)
    rows['table_cells'][0]['missing_reason'] = 'not_observed'
    with pytest.raises(psycopg.errors.CheckViolation,match='table_cell_value_xor_reason'), db.transaction():
        f.publish(r,**rows)
    assert f.scalar('SELECT count(*) FROM doc.document') == 0
    del rows['table_cells'][0]['missing_reason']
    f.publish(r,**rows)
    assert f.scalar('SELECT text_raw FROM doc.table_cell') == '100,00'
    assert f.scalar('SELECT quote_exact FROM fact.claim') == 'Synthetic cost 100.'
    assert f.scalar('SELECT reading_id FROM doc.passage') == r


@pytest.mark.parametrize('change', ['unknown','clock','binary_number','bad_period_frequency','foreign_evidence'])
def test_writer_rejects_invalid_inputs(f,db,change):
    e, ev, _ = f.edition()
    obs = f.obs(ev)
    payload = dict(observations=[obs])
    if change=='unknown': payload['surprise'] = []
    elif change=='clock': obs['known_from'] = '1990-01-01'
    elif change=='binary_number': obs['value_num'] = 100.1
    elif change=='bad_period_frequency': obs['period_key'] = '2023-Q1'
    else: obs['evidence_id'] = str(f.capture('2026-03-01')[1])
    r = f.reading(e)
    message={'unknown':'unknown fields','clock':'unknown fields','binary_number':'decimal string',
             'bad_period_frequency':'Period must match','foreign_evidence':'Evidence does not belong'}[change]
    with pytest.raises(psycopg.Error,match=message), db.transaction():
        f.publish(r,**payload)
    assert f.scalar('SELECT status FROM core.reading WHERE id=%s',(r,)) == 'running'


def test_inference_assertion_is_stored_but_not_primary(f):
    e, ev, _ = f.edition()
    ids = [str(uuid4()),str(uuid4())]
    f.publish(f.reading(e),records=[dict(id=i,kind='entity',lineage_key=i,evidence_id=str(ev),data=dict(entity_type='project')) for i in ids])
    r = f.reading(None,role='inference')
    f.publish(r,records=[dict(kind='assertion',lineage_key='link',evidence_id=str(ev),data=dict(subject_id=ids[0],object_id=ids[1],predicate='about',basis='inferred',method='fixture'))])
    assert f.scalar('SELECT count(*) FROM fact.assertion') == 1
    assert f.scalar("SELECT count(*) FROM core.records_at('infinity','infinity','assertion')") == 0


def test_lifecycle_and_no_late_insert(f,db):
    e, ev, _ = f.edition()
    r = f.reading(e)
    f.publish(r,observations=[f.obs(ev)])
    with pytest.raises(psycopg.Error), db.transaction():
        f.publish(r,observations=[f.obs(ev,'99')])
    with pytest.raises(psycopg.Error), db.transaction():
        db.execute("UPDATE core.reading SET status='failed' WHERE id=%s",(r,))
    assert f.at()[0][1] == 100


def test_complete_scope_must_be_explicit(f,db):
    e, ev, _ = f.edition(complete='complete_scoped')
    with pytest.raises(psycopg.Error), db.transaction():
        f.publish(f.reading(e),observations=[f.obs(ev)])


def test_claim_cannot_forge_quote_verification(f,db):
    e, ev, sha = f.edition()
    rows = document_rows(e,ev,sha)
    rows['records'][0]['data']['quote_exact'] = 'Synthetic cost 999.'
    with pytest.raises(psycopg.Error,match='Verified quote'), db.transaction():
        f.publish(f.reading(e),**rows)


def test_publish_inside_savepoint(f,db):
    e, ev, _ = f.edition()
    r = f.reading(e)
    with db.transaction():
        f.publish(r,observations=[f.obs(ev)])
    assert f.at()[0][1] == 100


def test_published_reading_rejects_late_envelope_even_same_transaction(f,db):
    e, ev, _ = f.edition()
    r = f.reading(e)
    f.publish(r,observations=[f.obs(ev)])
    with pytest.raises(psycopg.Error), db.transaction():
        db.execute("""INSERT INTO core.record(kind,lineage_key,reading_id,evidence_id,state)
            VALUES ('statement','late',%s,%s,'present')""",(r,ev))


def test_document_cannot_rebind_an_unrelated_artifact(f,db):
    e, ev, sha = f.edition()
    rows = document_rows(e,ev,sha)
    rows['documents'][0]['artifact_sha'] = f.capture()[2]
    with pytest.raises(psycopg.Error,match='Document bytes'), db.transaction():
        f.publish(f.reading(e),**rows)


def test_explicit_complete_scope_rejects_outside_cells(f,db):
    e,ev,_ = f.edition(complete='complete_scoped',scope={'series_ids':[str(f.series)],'period_keys':['2022']})
    with pytest.raises(psycopg.Error,match='outside.*scope'), db.transaction():
        f.publish(f.reading(e),observations=[f.obs(ev,period='2023')])


def test_failed_or_abandoned_reading_is_terminal(f,db):
    e, _, _ = f.edition()
    r = f.reading(e)
    assert f.scalar("SELECT (core.finish_reading(%s,'failed')).status",(r,)) == 'failed'
    with pytest.raises(psycopg.Error), db.transaction():
        f.publish(r)
    assert f.at() == []


def test_decimal_status_or_reason_cells(f):
    e, ev, _ = f.edition()
    rows = [f.obs(ev,'10263',period='2010'),f.obs(ev,'7710',period='2014')]
    missing = f.obs(ev,None,period='2015')
    missing.update(value_raw=':',value_status=None,missing_reason='not_observed',flags=[':'])
    rows.append(missing)
    f.publish(f.reading(e),observations=rows)
    assert sorted((x[1],x[2]) for x in f.at() if x[1] is not None) == [(7710,'7710'),(10263,'10263')]
    assert f.scalar("SELECT missing_reason FROM stats.observation WHERE period_key='2015'") == 'not_observed'


def test_private_helpers_not_public_and_read_functions_stable(f):
    assert f.scalar("""SELECT count(*) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        CROSS JOIN LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
        WHERE n.nspname IN ('core','stats') AND a.grantee=0 AND a.privilege_type='EXECUTE'""") == 0
    assert f.scalar("""SELECT bool_and(p.provolatile='s') FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE (n.nspname,p.proname) IN (('core','readings_at'),('core','records_at'),('stats','observations_at'))""")


def test_acquisition_role_can_publish_only_via_public_function(f,db):
    e,ev,_ = f.edition()
    r = f.reading(e)
    payload = f.publication_rows(r,observations=[f.obs(ev)])
    db.execute('SET LOCAL ROLE acq_writer')
    db.execute('SELECT core.publish_reading(%s,%s)', (r,Jsonb(payload)))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute("INSERT INTO core.record(kind,lineage_key,reading_id,state) VALUES ('statement','x',%s,'present')",(r,))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        f.scalar('SELECT core._record(%s,%s)',(r,Jsonb(statement(ev))))
    db.execute('RESET ROLE')
    assert f.at()[0][1] == 100


def test_acquisition_cannot_publish_document_group(f,db):
    e,ev,sha = f.edition()
    r = f.reading(e)
    payload = f.publication_rows(r,**document_rows(e,ev,sha))
    db.execute('SET LOCAL ROLE acq_writer')
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute('SELECT core.publish_reading(%s,%s)', (r,Jsonb(payload)))
    db.execute('RESET ROLE')
    assert f.scalar('SELECT count(*) FROM doc.document') == 0


def test_python_client_publishes_without_committing_callers_transaction():
    """Current Python publication uses explicit synthetic inputs on the current schema."""
    import runpy
    from pathlib import Path
    from tempfile import TemporaryDirectory
    from infra.containers.test_support import migrated_test_database
    from railway_engine.db.time import CanonicalWriter
    from railway_engine.storage import Storage

    root = Path(__file__).resolve().parents[3]
    Inputs = runpy.run_path(str(root / "tests/engine/EI/conftest.py"))["Inputs"]
    parent = Path.home() / "railway-data/b-evpub/tests"
    assert (Path.home() / "railway-data/README.md").is_file()
    parent.mkdir(parents=True, exist_ok=True)
    with (
        migrated_test_database(
            None, "postgresql://postgres@127.0.0.1:55430/postgres"
        ) as url,
        TemporaryDirectory(dir=parent) as raw,
        psycopg.connect(url) as db,
    ):
        inputs = Inputs(db, Storage(raw, db))
        client = CanonicalWriter(db)
        dataset = db.execute(
            "SELECT dataset_id FROM core.edition WHERE id=%s", (inputs.edition,)
        ).fetchone()[0]
        series = client.create_series(
            dict(
                dataset_id=str(dataset),
                series_key="synthetic-T",
                dimensions={"freq":"A"},
                unit_code="TEST",
            )
        )
        ev = str(uuid4())
        pin = inputs.register()
        r = inputs.reading(pin)
        rows = dict(
            input_manifest_sha=pin,
            evidence=[
                dict(
                    id=ev,
                    artifact_sha=inputs.data,
                    selector_type="json_pointer",
                    selector={"pointer": "/"},
                    selector_digest="1" * 64,
                    retention="original_bytes",
                    display="full",
                    strength="native_verified",
                )
            ],
            observations=[
                dict(
                    series_id=str(series),
                    period_key="2023",
                    evidence_id=ev,
                    value_num="12.34",
                    value_raw="12.34",
                    value_status="observed",
                )
            ],
        )
        with db.transaction(force_rollback=True):
            published = client.publish_reading(r, rows)
            assert published["status"] == "published"
            assert client.observations_at(
                [series], source_asof="infinity", system_asof="infinity"
            )[0]["value_num"] == Decimal("12.34")
        assert (
            db.execute("SELECT status FROM core.reading WHERE id=%s", (r,)).fetchone()[
                0
            ]
            == "running"
        )


def test_search_can_append_to_published_reading_without_changing_facts(f,db):
    e,ev,sha=f.edition()
    rows=document_rows(e,ev,sha)
    r=f.reading(e)
    stamp=f.publish(r,**rows)
    chunk=str(uuid4())
    search=dict(chunks=[dict(id=chunk,document_id=rows['documents'][0]['id'],ordinal=0,search_text='Synthetic cost 100.',language='en',token_count=4)],
        chunk_passages=[dict(chunk_id=chunk,passage_id=rows['passages'][0]['id'],ordinal=0,char_start=0,char_end=19)],
        chunk_embeddings=[dict(chunk_id=chunk,model='synthetic',model_revision='1',dimension=2,input_digest='0'*64,vec='[1,0]',state='ready')])
    from railway_engine.db.time import CanonicalWriter
    assert CanonicalWriter(db).append_search(r,search)==3
    assert f.scalar('SELECT count(*) FROM doc.chunk')==1
    assert f.scalar('SELECT published_at FROM core.reading WHERE id=%s',(r,))==stamp
    assert f.scalar('SELECT count(*) FROM core.record')==1
    with pytest.raises(psycopg.Error),db.transaction():
        f.scalar('SELECT doc.append_search(%s,%s)',(r,Jsonb({'records':[statement(ev)]})))
    with pytest.raises(psycopg.Error),db.transaction():
        f.scalar('SELECT doc.append_search(%s,%s)',(r,Jsonb(search)))
    assert f.scalar('SELECT count(*) FROM doc.chunk')==1


def test_document_role_cannot_publish_statistics(f,db):
    # A test-only processor registration; do not change provider-owned manifests.
    processor='t.document@1'
    db.execute('''INSERT INTO ops.processor SELECT %s,'doc_writer',lane,queue_key,priority_class,max_attempts,retryable_errors,
        backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,cost_class,model_role_label,
        concurrency_cap,network,event_fields,continuations,handler,test_ref,created_at
        FROM ops.processor WHERE processor_key=%s''',(processor,f.processor))
    e,ev,sha=f.edition()
    r=f.scalar('SELECT core.start_reading(%s,%s,%s,%s)',(e,processor,'1','0'*64))
    statistics=f.publication_rows(r,observations=[f.obs(ev)])
    documents=f.publication_rows(r,**document_rows(e,ev,sha))
    db.execute('SET LOCAL ROLE doc_writer')
    with pytest.raises(psycopg.errors.InsufficientPrivilege,match='cannot write statistics'),db.transaction():
        db.execute('SELECT core.publish_reading(%s,%s)', (r,Jsonb(statistics)))
    db.execute('SELECT core.publish_reading(%s,%s)', (r,Jsonb(documents)))
    db.execute('RESET ROLE')
    assert f.scalar('SELECT count(*) FROM doc.passage')==1


def test_client_preparation_and_terminal_failure(f,db):
    from railway_engine.db.time import CanonicalWriter
    client=CanonicalWriter(db)
    ds=client.create_dataset(dict(source_id=f.source,publisher_code='second',release_lineage='1',title='Fixture',domain='stats'))
    series=client.create_series(dict(dataset_id=ds,series_key='A.SECOND',dimensions={'freq':'A'},unit_code='UNIT'))
    fetch,_,sha=f.capture()
    ed=client.register_edition(dict(dataset_id=ds,edition_key=sha,first_fetch_id=fetch,captured_basis='captured',scope={},completeness='partial'))
    r=client.start_reading(ed,f.processor,'2','0'*64)
    assert client.start_reading(ed,f.processor,'2','0'*64)==r
    assert client.finish_reading(r,'abandoned')['status']=='abandoned'
    assert client.observations_at([series])==[]


def test_claim_cannot_cite_a_passage_from_another_edition(f,db):
    e,ev,sha=f.edition()
    rows=document_rows(e,ev,sha)
    f.publish(f.reading(e),**rows)
    e2,ev2,_=f.edition('2026-02-01')
    claim=rows['records'][0]
    claim['evidence_id']=str(ev2)
    with pytest.raises(psycopg.Error,match='passage.*edition'),db.transaction():
        f.publish(f.reading(e2),records=[claim])


def test_complete_scope_rejects_outside_record_lineage(f,db):
    e,ev,_=f.edition(complete='complete_scoped',scope={'lineage_keys':['allowed']})
    with pytest.raises(psycopg.Error,match='outside.*scope'),db.transaction():
        f.publish(f.reading(e),records=[statement(ev,key='outside')])
