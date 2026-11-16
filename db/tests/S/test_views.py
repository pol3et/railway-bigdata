"""Synthetic fixtures published through the real merged T functions and S grants."""
from uuid import uuid4
import hashlib
import psycopg
from psycopg.types.json import Jsonb
from .test_serving import insert, call, role, context, refused


def processor(db,key='test.s@1',owner='acq_writer'):
    db.execute("""INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,
        max_attempts,backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,
        cost_class,concurrency_cap,network,event_fields,handler,test_ref)
        VALUES (%s,%s,'cpu','s_test','admin',1,'{}',60,10,'test:{id}','{}','{}',
        'none',1,'none','{}','synthetic:handler','db/tests/S') ON CONFLICT DO NOTHING""",(key,owner))


class Publication:
    def __init__(self,db):
        self.db=db
        self.processor='test.s_'+uuid4().hex+'@1'
        processor(db,self.processor)
        source=insert(db,'raw.source',source_key=uuid4().hex,publisher_label='Synthetic S',kind='statistical')
        from pathlib import Path
        from io import BytesIO
        from railway_engine.storage import Storage
        self.source=source
        root=Path.home()/"t9/<user>/data/RAILWAY/b-evpub/S"/uuid4().hex
        assert (Path.home()/"t9/README.md").is_file()
        root.mkdir(parents=True)
        self.storage=Storage(root,db)
        self.sha=sha=self.storage.put(BytesIO(b"Synthetic S input "+uuid4().bytes),dict(source_id=str(source),artifact_class="publisher_response",durability="original",retention_class="original",run_id=None,media_type="text/plain"))["sha256"]
        fetch=insert(db,'raw.fetch',source_id=source,request_key='synthetic',requested_uri='https://example.org/synthetic',request=Jsonb({}),trigger='manual',capture_kind='http',outcome='new_bytes',artifact_sha=sha,captured_at='2026-01-01')
        self.evidence=insert(db,'raw.evidence',artifact_sha=sha,selector_type='json_pointer',selector=Jsonb({'pointer':'/synthetic'}),selector_digest='e'*64,retention='original_bytes',display='full',strength='native_verified')
        with role(db,'acq_writer'):
            self.dataset=call(db,'core.create_dataset',{'source_id':str(source),'publisher_code':'synthetic','release_lineage':'1','title':'Synthetic S','domain':'stats'})
            self.edition=call(db,'core.register_edition',{'dataset_id':str(self.dataset),'edition_key':sha,'first_fetch_id':str(fetch),'captured_basis':'captured','scope':{},'completeness':'partial'})

    def record(self,kind,data,lineage=None):
        return dict(id=str(uuid4()),kind=kind,lineage_key=lineage or uuid4().hex,evidence_id=str(self.evidence),data=data)

    def publish(self,records=None,observations=None,version='1',reading_role='primary'):
        with role(self.db,'acq_writer'):
            from railway_engine.documents.publication.lineage import register_capture_inputs,config_digest
            pin=register_capture_inputs(self.db,self.storage,source_id=self.source,sha=self.sha,processor_key=self.processor,processor_version=version,settings={"fixture":"S"},code_path=__file__)
            rid=call(self.db,'core.start_reading',self.edition,self.processor,version,config_digest('a'*64,pin),reading_role)
            return self.db.execute('SELECT (core.publish_reading(%s,%s)).published_at',(rid,Jsonb({'input_manifest_sha':pin,'records':records or [],'observations':observations or []}))).fetchone()[0]


def test_link_status_controls_number_eligibility(db):
    f=Publication(db)
    project=f.record('entity',{'entity_type':'project'})
    grant=f.record('entity',{'entity_type':'funding_record'})
    money=f.record('money_flow',dict(context_id=grant['id'],kind='commitment',amount='100.01',amount_raw='100.01',currency='EUR',currency_source='publisher',price_basis='current',vat_basis='unknown',determination='reported',balance_role='total'))
    link=f.record('assertion',dict(subject_id=grant['id'],predicate='funds',object_id=project['id'],basis='inferred',method='synthetic'))
    before=f.publish([project,grant,money,link])
    db.execute("INSERT INTO review.item_kind(key,label_space,payload_schema,apply_action) VALUES ('match.funding_funds_project',ARRAY['accept','reject'],'{}','link')")
    item=insert(db,'review.item',kind='match.funding_funds_project',subject_record_id=link['id'],payload=Jsonb({}),payload_sha256='a'*64,origin='owner')
    user=insert(db,'app.user_account',display_name='Synthetic reviewer',platform_role='editor')
    def amounts(at):
        with role(db,'rail_record_reader'):
            return db.execute("SELECT amount FROM agent_v.project_money_at(%s,'infinity',%s)",(project['id'],at)).fetchall()
    assert amounts(before)==[]
    accepted,accepted_at=db.execute("INSERT INTO review.decision(item_id,basis,label,decided_by_user_id,decided_at) VALUES (%s,'human','accept',%s,clock_timestamp()) RETURNING id,decided_at",(item,user)).fetchone()
    assert [str(x[0]) for x in amounts(accepted_at)]==['100.01']
    rejected_at=db.execute("INSERT INTO review.decision(item_id,basis,label,decided_by_user_id,reverses_decision_id,decided_at) VALUES (%s,'reversal','reject',%s,%s,clock_timestamp()) RETURNING decided_at",(item,user,accepted)).fetchone()[0]
    assert amounts(rejected_at)==[]
    assert [str(x[0]) for x in amounts(accepted_at)]==['100.01']


def test_records_use_both_clocks_and_hide_shadow(db):
    f=Publication(db)
    old=f.record('entity',{'entity_type':'project'},'same')
    t1=f.publish([old])
    new=f.record('entity',{'entity_type':'project'},'same')
    t2=f.publish([new],version='2')
    shadow=f.record('entity',{'entity_type':'project'},'same')
    t3=f.publish([shadow],version='3',reading_role='shadow')
    with role(db,'rail_record_reader'):
        assert str(db.execute("SELECT id FROM agent_v.records_at('2026-02-01',%s)",(t1,)).fetchone()[0])==old['id']
        assert str(db.execute("SELECT id FROM agent_v.records_at('2026-02-01',%s)",(t3,)).fetchone()[0])==new['id']
        assert db.execute("SELECT id FROM agent_v.records_at('2025-12-31',%s)",(t3,)).fetchall()==[]


def test_statistics_28_cells_preserve_gap_and_raw_flags(db):
    """Synthetic shape fixture; intermediate numbers are not course evidence."""
    f=Publication(db)
    observations=[]
    for country in ('AT','HU'):
        with role(db,'acq_writer'):
            series=call(db,'stats.create_series',{'dataset_id':str(f.dataset),'series_key':country,'dimensions':{'freq':'A','geo':country},'unit_code':'MIO_PKM'})
        for year in range(2010,2024):
            missing=country=='HU' and year>=2015
            value=None if missing else {('AT',2010):'10263',('AT',2023):'14435',('HU',2010):'7653',('HU',2014):'7710'}.get((country,year),'1')
            observations.append(dict(series_id=str(series),period_key=str(year),evidence_id=str(f.evidence),value_num=value,value_raw=':' if missing else value,value_status=None if missing else 'observed',missing_reason='not_observed' if missing else None,flags=[':'] if missing else []))
    t=f.publish(observations=observations)
    with role(db,'rail_stats_reader'):
        rows=db.execute("SELECT value_num,missing_reason,flags FROM agent_v.observations_at('infinity',%s)",(t,)).fetchall()
    assert len(rows)==28
    assert sum(r[1]=='not_observed' for r in rows)==9
    assert all(r[0] is None and r[2]==[':'] for r in rows if r[1])


def test_link_lineage_rejects_unrelated_or_unaccepted_decision(db,context):
    from .test_serving import save
    f=Publication(db)
    a,b=[f.record('entity',{'entity_type':'project'}) for _ in range(2)]
    link=f.record('assertion',dict(subject_id=a['id'],predicate='funds',object_id=b['id'],basis='inferred',method='synthetic'))
    f.publish([a,b,link])
    db.execute("INSERT INTO review.item_kind(key,label_space,payload_schema,apply_action) VALUES ('synthetic',ARRAY['accept','reject'],'{}','link')")
    item=insert(db,'review.item',kind='synthetic',subject_record_id=link['id'],payload=Jsonb({}),payload_sha256='a'*64,origin='owner')
    decision,stamp=db.execute("INSERT INTO review.decision(item_id,basis,label,decided_by_user_id,decided_at) VALUES (%s,'human','reject',%s,clock_timestamp()) RETURNING id,decided_at",(item,context['user_id'])).fetchone()
    with refused(db,psycopg.errors.InvalidParameterValue):
        save(db,dict(context,system_asof=stamp.isoformat()),[{'x':'1'}],[{'output_row_key':'0','output_column':'x','input_record_id':link['id'],'role':'link','decision_id':str(decision)}])


def test_document_writer_has_only_public_entrypoints(db):
    with role(db,'doc_writer'):
        assert db.execute("SELECT has_function_privilege(current_user,'core.publish_reading(uuid,jsonb)','EXECUTE'),has_function_privilege(current_user,'doc.append_search(uuid,jsonb)','EXECUTE')").fetchone()==(True,True)
        with refused(db): db.execute("SELECT core._insert_row('stats.series','{}')")
        with refused(db): db.execute("SELECT stats.create_series('{}')")


def test_current_view_sees_publication_in_same_transaction(db):
    f=Publication(db)
    row=f.record('entity',{'entity_type':'project'})
    f.publish([row])
    with role(db,'rail_record_reader'):
        assert db.execute('SELECT id FROM agent_v.records WHERE id=%s',(row['id'],)).fetchone() is not None
