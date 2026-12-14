"""Stage-one synthetic saved-target fixtures, not evpub publication evidence."""
from copy import deepcopy
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
import json
import sys

import pytest
from PIL import Image

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))


@pytest.fixture
def target():
    return dict(run_id=str(uuid4()),evidence_id=str(uuid4()),passage_id=str(uuid4()),read_handle='h_'+uuid4().hex,start=0,end=8)


@pytest.fixture
def resolved(target):
    quote='🚆 Cafe\u0301!'
    target['end']=len(quote)
    locator=dict(page=3,page_size_pt=dict(width=600,height=800),boxes_pt=[[60,80,300,160]],boxes_norm=[[.1,.1,.5,.2]],
                 char_offsets=dict(start=0,end=len(quote)),selector=dict(selector_type='pdf_region',page=3,bbox=[60,80,300,160],bbox_norm=[.1,.1,.5,.2]))
    window=dict(passage_id=target['passage_id'],document_id=str(uuid4()),page=3,text=quote,untrusted=True,instruction_like_text=False,start=0,end=len(quote),next_offset=None,
                extraction='parsed',strength='text_layer_verified',evidence_id=target['evidence_id'],retention='original_bytes',display='full',heading_path=[],language='de',locator=locator)
    return dict(context={},manifest_handle='h_'+uuid4().hex,window=window,artifacts=[],resolution=dict(kind='passage',
        source=dict(source_id=str(uuid4()),publisher_label='Synthetic public body',title='Audit',edition_ref=str(uuid4())),
        artifact_sha='a'*64,selector=locator['selector'],quote_exact=quote,retention='original_bytes',display='full',strength='text_layer_verified',
        known_from='2026-11-15T00:00:00Z',stored_at='2026-11-16T00:00:00Z',processed_at='2026-11-16T00:00:00Z',publisher_url='https://example.invalid/audit.pdf',
        viewer_payload=dict(kind='document',locator=locator,image_sha_thumb=None,image_sha_view='b'*64)))


@pytest.fixture
def image_fixture(tmp_path,resolved):
    from railway_engine.storage import Storage
    raw=tmp_path/'raw';raw.mkdir(); marker=tmp_path/'README.md';marker.write_text('Synthetic volume')
    buf=BytesIO();Image.new('RGB',(60,80),'white').save(buf,format='PNG');data=buf.getvalue();image_sha=sha256(data).hexdigest()
    path=raw/Storage.key(image_sha);path.parent.mkdir(parents=True);path.write_bytes(data)
    resolved['resolution']['viewer_payload']['image_sha_view']=image_sha
    resolved['artifacts']=[dict(sha256=image_sha,byte_count=len(data),storage_key=Storage.key(image_sha),media_type='image/png')]
    original_data=b'Synthetic original';original_sha=sha256(original_data).hexdigest()
    original_path=raw/Storage.key(original_sha);original_path.parent.mkdir(parents=True);original_path.write_bytes(original_data)
    resolved['resolution']['artifact_sha']=original_sha
    resolved['artifacts'].append(dict(sha256=original_sha,byte_count=len(original_data),storage_key=Storage.key(original_sha),media_type='application/pdf'))
    return SimpleNamespace(raw=raw,marker=marker,data=data,sha=image_sha,path=path,original_path=original_path)


@pytest.fixture(scope='session')
def database_url():
    from infra.containers.test_support import migrated_test_database
    with migrated_test_database(None,'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        yield url


@pytest.fixture
def document_db(database_url,tmp_path,request):
    """Direct immutable SQL fixture, not a publisher substitute or frozen-read test."""
    import psycopg
    from psycopg.types.json import Jsonb
    from datetime import datetime,UTC,timedelta
    from railway_engine.storage import Storage
    with psycopg.connect(database_url,autocommit=True) as db,db.transaction(force_rollback=True):
        def call(name,*args):
            return db.execute('SELECT conv.'+name+'('+','.join(['%s']*len(args))+')',tuple(Jsonb(v) if isinstance(v,(dict,list)) else v for v in args)).fetchone()[0]
        scope=dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
                   user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]))
        boot=call('stream_bootstrap',scope,dict(client_request_id=str(uuid4()),title='DV synthetic saved target'))
        req=dict(conversation_id=boot['conversation_id'],client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Synthetic document target'),selection=[],answer_to=None,report_id=boot['report_id'])
        context=call('stream_admit',scope,req,datetime.now(UTC)+timedelta(seconds=45))['context']
        raw=tmp_path/'raw';raw.mkdir();marker=tmp_path/'README.md';marker.write_text('Synthetic fixture')
        source=str(db.execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES(%s,'Synthetic body','document') RETURNING id",('dv-'+uuid4().hex,)).fetchone()[0])
        storage=Storage(raw,db,mount_marker=marker)
        def put(data,kind,media):
            return storage.put(BytesIO(data),dict(source_id=source,artifact_class=kind,durability='original' if kind=='document_original' else 'regenerable',retention_class='original' if kind=='document_original' else 'regenerable',run_id=None,media_type=media))['sha256']
        original=put(b'Synthetic original document','document_original','application/pdf')
        out=BytesIO();Image.new('RGB',(60,80),'white').save(out,format='PNG');image=put(out.getvalue(),'page_image','image/png')
        fetch=db.execute("INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha) VALUES(%s,'fixture','https://example.invalid/audit.pdf','{}','manual','http','new_bytes',%s) RETURNING id",(source,original)).fetchone()[0]
        dataset=db.execute("INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain) VALUES(%s,'DV','1','Synthetic audit','documents') RETURNING id",(source,)).fetchone()[0]
        edition=db.execute("INSERT INTO core.edition(dataset_id,edition_key,first_fetch_id,captured_basis,scope,completeness,captured_at) VALUES(%s,'fixture',%s,'captured','{}','partial',now()) RETURNING id",(dataset,fetch)).fetchone()[0]
        processor='dv.fixture_'+uuid4().hex+'@1'
        db.execute("""INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,max_attempts,backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,cost_class,concurrency_cap,network,event_fields,handler,test_ref)
        VALUES(%s,'doc_writer','cpu','fixture','scheduled',1,'{}',60,10,'fixture','{}','{}','none',1,'none','{}','fixture:parse','tests/engine/DV')""",(processor,))
        reading=db.execute("INSERT INTO core.reading(edition_id,processor_key,processor_version,config_digest,role,status,reason,published_at) VALUES(%s,%s,'1',%s,'primary','published','initial',now()) RETURNING id",(edition,processor,'0'*64)).fetchone()[0]
        document=db.execute("INSERT INTO doc.document(edition_id,artifact_sha,doc_type,title,issuer_label,languages,retention,display) VALUES(%s,%s,'audit_report','Synthetic audit','Synthetic body','{de}','original_bytes','full') RETURNING id",(edition,original)).fetchone()[0]
        db.execute("INSERT INTO doc.parse_run(reading_id,pipeline_version,status) VALUES(%s,'synthetic-DV','text_ready')",(reading,))
        db.execute("INSERT INTO doc.page(reading_id,page_no,width_pt,height_pt,status,text_available,image_sha_view) VALUES(%s,3,600,800,'accepted',true,%s)",(reading,image))
        text='🚆 Cafe\u0301: exact saved words.';selector=dict(selector_type='pdf_region',page=3,bbox=[60,80,300,160],bbox_norm=[.1,.1,.5,.2])
        evidence=str(db.execute("INSERT INTO raw.evidence(artifact_sha,selector_type,selector,selector_digest,retention,display,strength) VALUES(%s,'pdf_region',%s,%s,'original_bytes','full','text_layer_verified') RETURNING id",(original,Jsonb(selector),sha256(json.dumps(selector).encode()).hexdigest())).fetchone()[0])
        passage=str(db.execute("INSERT INTO doc.passage(reading_id,document_id,ordinal,kind,text,page_no,bbox,bbox_norm,language,strength,retention,display,evidence_id) VALUES(%s,%s,0,'paragraph',%s,3,ARRAY[60,80,300,160],ARRAY[.1,.1,.5,.2],'de','text_layer_verified','original_bytes','full',%s) RETURNING id",(reading,document,text,evidence)).fetchone()[0])
        manifest=dict(version=2,representations=dict(documents=[str(document)],passages=[passage],evidence=[evidence],pages=[dict(reading_id=str(reading),page_no=3)]),readings=[str(reading)])
        if getattr(request,'param',None)=='unsorted':manifest['catalogue']={'metrics':['synthetic-z','synthetic-a']}
        canonical=db.execute('SELECT serve._canonical_manifest(%s)',(Jsonb(manifest),)).fetchone()[0]
        digest=db.execute('SELECT serve._digest(%s)',(Jsonb(manifest),)).fetchone()[0]
        db.execute('INSERT INTO serve.evidence_manifest VALUES(%s,%s,%s,%s,%s,%s)',(context['workspace_id'],context['conversation_id'],context['task_id'],context['agent_run_id'],digest,Jsonb(canonical)))
        locator=dict(page=3,page_size_pt=dict(width=600,height=800),boxes_pt=[[60,80,300,160]],boxes_norm=[[.1,.1,.5,.2]],char_offsets=dict(start=0,end=len(text)),selector=selector)
        window=dict(passage_id=passage,document_id=str(document),page=3,text=text,untrusted=True,instruction_like_text=False,start=0,end=len(text),next_offset=None,extraction='parsed',strength='text_layer_verified',evidence_id=evidence,retention='original_bytes',display='full',heading_path=[],language='de',locator=locator)
        manifest_handle='h_'+uuid4().hex;handle='h_'+uuid4().hex
        for h,kind,output,extra in [(manifest_handle,'stats_query',[],dict(manifest=manifest)),(handle,'passage_window',[window],dict(manifest_handle=manifest_handle))]:
            extra.update(task_id=context['task_id'],evidence_manifest_sha=digest)
            if kind=='passage_window' and getattr(request,'param',None) in ('task_id','evidence_manifest_sha'):
                extra.pop(request.param)
            db.execute("""INSERT INTO serve.derived_result(workspace_id,conversation_id,agent_run_id,handle,kind,normalised_args,source_asof,source_time_basis,system_asof,engine,engine_version,status,output,render_tables,row_count,input_manifest_digest,output_digest,evidence_manifest_sha)
            VALUES(%s,%s,%s,%s,%s,%s,now(),'captured',now(),'postgres','DV-synthetic','success',%s,%s,%s,%s,%s,%s)""",(context['workspace_id'],context['conversation_id'],context['agent_run_id'],h,kind,Jsonb({'private_manifest_version':2} if kind=='stats_query' else {}),Jsonb(output),Jsonb(extra),len(output),'0'*64,'1'*64,digest))
        target=dict(run_id=context['agent_run_id'],evidence_id=evidence,passage_id=passage,read_handle=handle,start=0,end=len(text))
        claim=dict(id='c1',text=text,relation='quoted',quote_refs=[dict(ref='q1',passage_id=passage,start=0,end=len(text))],evidence_ids=[evidence],value_refs=[],corroborated_by=[],independence=None)
        event=dict(seq=1,part_id='a:'+context['agent_run_id'],type='data-answer',data=dict(claims=[claim]))
        display=dict(claims=[dict(claim_id='c1',segments=[dict(kind='quote',text=text,ref=claim['quote_refs'][0],evidence_ids=[evidence])])])
        def cite(checked=display): call('stream_append',context,event,checked)
        def cite_widget(*,version=1,quote=text,source_handle=handle):
            wid=db.execute("INSERT INTO serve.widget(workspace_id,created_by,title,origin_conversation_id) VALUES(%s,%s,'Synthetic passage',%s) RETURNING id",(context['workspace_id'],context['user_id'],context['conversation_id'])).fetchone()[0]
            spec=dict(sources=[dict(handle=source_handle)],view=dict(preset='table'))
            first_version=db.execute("""INSERT INTO serve.widget_version(widget_id,version,workspace_id,edit_id,agent_run_id,actor,origin,summary,spec,schema_version,spec_hash,data_hash,metadata_hash)
                VALUES(%s,1,%s,%s,%s,'agent','chat','Synthetic passage',%s,2,%s,%s,%s) RETURNING widget_version_id""",(wid,context['workspace_id'],uuid4(),context['agent_run_id'],Jsonb(spec),'0'*64,'1'*64,'2'*64)).fetchone()[0]
            if version == 2:
                other_spec = dict(sources=[dict(handle='h_'+'0'*32)], view=dict(preset='table'))
                db.execute("""INSERT INTO serve.widget_version(widget_id,version,workspace_id,parent_version,parent_version_id,edit_id,agent_run_id,actor,origin,summary,spec,schema_version,spec_hash,data_hash,metadata_hash)
                    VALUES(%s,2,%s,1,%s,%s,%s,'agent','chat','Different source',%s,2,%s,%s,%s)""",(wid,context['workspace_id'],first_version,uuid4(),context['agent_run_id'],Jsonb(other_spec),'3'*64,'4'*64,'5'*64))
            row=dict(row_id=f'{passage}:0:{len(text)}',values=dict(quote=quote,page=3),cells={},evidence_ids=[evidence])
            call('stream_append',context,dict(seq=1,part_id='w:'+str(wid),type='data-widget',data=dict(widget_id=str(wid),version=version,render_tables=dict(main=[row]))),None)
        yield SimpleNamespace(db=db,call=call,scope=scope,context=context,target=target,window=window,original=original,image=image,cite=cite,cite_widget=cite_widget,raw=raw,marker=marker)
