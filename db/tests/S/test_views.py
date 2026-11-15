"""Small synthetic history; link decisions never become mutable assertion status."""
from uuid import uuid4
from psycopg.types.json import Jsonb
from test_serving import insert, call, role, context


def reading(db, version='1', capture='2026-01-01', published='2026-01-02', edition=None, processor='test.s@1', reading_role='primary'):
    db.execute("""INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,
        max_attempts,backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,
        cost_class,concurrency_cap,network,event_fields,handler,test_ref)
        VALUES (%s,'data_owner','cpu','s_test','admin',1,'{}',60,10,'test:{id}','{}','{}',
        'none',1,'none','{}','synthetic:handler','db/tests/S') ON CONFLICT DO NOTHING""", (processor,))
    if edition is None:
        source=insert(db,'raw.source',source_key=uuid4().hex,publisher_label='Synthetic',kind='statistical')
        dataset=insert(db,'core.dataset',source_id=source,publisher_code='synthetic',release_lineage='1',title='Synthetic',domain='stats')
        edition=insert(db,'core.edition',dataset_id=dataset,edition_key=uuid4().hex,captured_basis='captured',scope=Jsonb({}),completeness='partial',captured_at=capture)
    rid=insert(db,'core.reading',edition_id=edition,processor_key=processor,processor_version=version,config_digest='a'*64,role=reading_role,status='published',reason='initial',published_at=published)
    return rid,edition


def record(db,rid,kind,lineage=None):
    return db.execute("""INSERT INTO core.record(kind,lineage_key,reading_id,known_from_basis,state,known_from,recorded_at)
        SELECT %s,%s,r.id,e.captured_basis,'present',e.captured_at,r.published_at
        FROM core.reading r JOIN core.edition e ON e.id=r.edition_id WHERE r.id=%s RETURNING id""",(kind,lineage or uuid4().hex,rid)).fetchone()[0]


def test_link_status_controls_number_eligibility(db):
    rid,_=reading(db)
    project,grant=[record(db,rid,'entity') for _ in range(2)]
    for eid,typ in ((project,'project'),(grant,'funding_record')):
        db.execute('INSERT INTO entity.entity(id,entity_type) VALUES (%s,%s)',(eid,typ))
    money=record(db,rid,'money_flow')
    db.execute("""INSERT INTO fact.money_flow(id,context_id,kind,amount,amount_raw,currency,currency_source,
        price_basis,vat_basis,determination,balance_role) VALUES (%s,%s,'commitment',100.01,'100.01','EUR',
        'publisher','current','unknown','reported','total')""",(money,grant))
    link=record(db,rid,'assertion')
    db.execute("INSERT INTO fact.assertion(id,subject_id,predicate,object_id,basis,method) VALUES (%s,%s,'funds',%s,'inferred','synthetic')",(link,grant,project))
    db.execute("INSERT INTO review.item_kind(key,label_space,payload_schema,apply_action) VALUES ('match.funding_funds_project',ARRAY['accept','reject'],'{}','link')")
    item=insert(db,'review.item',kind='match.funding_funds_project',subject_record_id=link,payload=Jsonb({}),payload_sha256='a'*64,origin='owner')
    user=insert(db,'app.user_account',display_name='Synthetic reviewer',platform_role='editor')
    def amounts(at):
        with role(db,'rail_record_reader'):
            return db.execute("SELECT amount FROM agent_v.project_money_at(%s,'2026-12-01',%s)",(project,at)).fetchall()
    assert amounts('2026-02-01') == []
    accepted=insert(db,'review.decision',item_id=item,basis='human',label='accept',decided_by_user_id=user,decided_at='2026-03-01')
    assert [str(x[0]) for x in amounts('2026-04-01')] == ['100.01']
    insert(db,'review.decision',item_id=item,basis='reversal',label='reject',decided_by_user_id=user,reverses_decision_id=accepted,decided_at='2026-05-01')
    assert amounts('2026-06-01') == []
    assert [str(x[0]) for x in amounts('2026-04-01')] == ['100.01']


def test_records_use_both_clocks_and_hide_shadow(db):
    first,edition=reading(db)
    old=record(db,first,'entity','same')
    newer,_=reading(db,version='2',published='2026-03-01',edition=edition)
    new=record(db,newer,'entity','same')
    shadow,_=reading(db,version='3',published='2026-04-01',edition=edition,reading_role='shadow')
    record(db,shadow,'entity','same')
    with role(db,'rail_record_reader'):
        assert db.execute("SELECT id FROM agent_v.records_at('2026-02-01','2026-02-01')").fetchall()==[(old,)]
        assert db.execute("SELECT id FROM agent_v.records_at('2026-02-01','2026-05-01')").fetchall()==[(new,)]
        assert db.execute("SELECT id FROM agent_v.records_at('2025-12-31','2026-05-01')").fetchall()==[]


def test_statistics_28_cells_preserve_gap_and_raw_flags(db):
    """Synthetic shape fixture; intermediate numbers are not course evidence."""
    rid,edition=reading(db)
    dataset=db.execute('SELECT dataset_id FROM core.edition WHERE id=%s',(edition,)).fetchone()[0]
    sha='d'*64
    db.execute("INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,durability) VALUES (%s,1,'text/plain',%s,'publisher_response','original')",(sha,'sha256/dd/dd/'+sha))
    evidence=insert(db,'raw.evidence',artifact_sha=sha,selector_type='json_pointer',selector=Jsonb({'pointer':'/synthetic'}),selector_digest='e'*64,retention='original_bytes',display='full',strength='native_verified')
    for country in ('AT','HU'):
        series=insert(db,'stats.series',dataset_id=dataset,series_key=country,dimensions=Jsonb({'freq':'A','geo':country}),unit_code='MIO_PKM')
        for year in range(2010,2024):
            missing=country=='HU' and year>=2015
            value= None if missing else {('AT',2010):'10263',('AT',2023):'14435',('HU',2010):'7653',('HU',2014):'7710'}.get((country,year),'1')
            oid=record(db,rid,'observation')
            db.execute("""INSERT INTO stats.observation(id,series_id,period_key,valid_period,value_num,value_raw,value_status,missing_reason,flags,content_digest)
                VALUES (%s,%s,%s,daterange(%s::date,%s::date),%s,%s,%s,%s,%s,%s)""",
                (oid,series,str(year),f'{year}-01-01',f'{year+1}-01-01',value,':' if missing else value,None if missing else 'observed','not_observed' if missing else None,[':'] if missing else [],'f'*64))
            db.execute("INSERT INTO stats.edition_observation(reading_id,series_id,period_key,observation_id,state,evidence_id) VALUES (%s,%s,%s,%s,'present',%s)",(rid,series,str(year),oid,evidence))
    with role(db,'rail_stats_reader'):
        rows=db.execute("SELECT value_num,missing_reason,flags FROM agent_v.observations_at('2026-12-01','2026-12-01')").fetchall()
    assert len(rows)==28
    assert sum(r[1]=='not_observed' for r in rows)==9
    assert all(r[0] is None and r[2]==[':'] for r in rows if r[1])


def test_link_lineage_rejects_unrelated_or_unaccepted_decision(db,context):
    from test_serving import save,refused
    import psycopg
    rid,_=reading(db)
    a,b=[record(db,rid,'entity') for _ in range(2)]
    link=record(db,rid,'assertion')
    db.execute("INSERT INTO fact.assertion(id,subject_id,predicate,object_id,basis,method) VALUES (%s,%s,'funds',%s,'inferred','synthetic')",(link,a,b))
    db.execute("INSERT INTO review.item_kind(key,label_space,payload_schema,apply_action) VALUES ('synthetic',ARRAY['accept','reject'],'{}','link')")
    item=insert(db,'review.item',kind='synthetic',subject_record_id=link,payload=Jsonb({}),payload_sha256='a'*64,origin='owner')
    decision=insert(db,'review.decision',item_id=item,basis='human',label='reject',decided_by_user_id=context['user_id'],decided_at='2026-02-01')
    with refused(db,psycopg.errors.InvalidParameterValue):
        save(db,context,[{'x':'1'}],[{'output_row_key':'0','output_column':'x','input_record_id':str(link),'role':'link','decision_id':str(decision)}])
