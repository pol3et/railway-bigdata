"""Register the web boundary; generated bindings still come from generate.py."""
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
BASE='https://railway.invalid/contracts/'

def obj(**props): return dict(type='object',properties=props,required=list(props),additionalProperties=False)
def string(n=2048): return dict(type='string',minLength=1,maxLength=n)
def nullable(v): return dict(anyOf=[v,dict(type='null')])
def ref(name): return {'$ref':BASE+'schema/web-search.schema.json#/$defs/'+name}
def read(path): return json.loads((ROOT/path).read_text())
def write(path,value):
    p=ROOT/path;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(json.dumps(value,indent=2)+'\n')

def main():
    uuid=dict(type='string',format='uuid'); integer=dict(type='integer',minimum=0)
    query=obj(query=string(400),preferred_domains=dict(type='array',items=string(253),minItems=1,maxItems=20,uniqueItems=True),
        start_date=nullable(dict(type='string',format='date')),end_date=nullable(dict(type='string',format='date')))
    admission=obj(**{k:uuid for k in ('workspace_id','user_id','conversation_id','report_id','offer_id','client_request_id')},
        offer_version=dict(type='integer',minimum=1),deadline_at=dict(type='string',format='date-time'))
    error=obj(code=string(50),message=string(500),retryable=dict(type='boolean'))
    lead=obj(lead_id=uuid,url=string(),title=string(300),publisher=string(253),published_at=nullable(dict(type='string',format='date-time')),
        date_basis=dict(enum=['provider_estimate','unknown']),retrieved_at=dict(type='string',format='date-time'),
        snippet=dict(type='string',maxLength=1000),untrusted=dict(const=True))
    usage=obj(reserved_credits=integer,reported_credits=nullable(integer),usage_known=dict(type='boolean'),latency_ms=integer,
        provider_result_count=nullable(integer),result_count=integer,rejected_count=integer)
    receipt=obj(attempt_id=uuid,status=dict(enum=['running','ok','empty','partial','blocked','cancelled','timeout','provider_error','usage_unknown']),
        leads=dict(type='array',items=ref('Lead'),maxItems=5),usage=ref('Usage'),error=nullable(ref('Error')))
    offer=obj(offer_id=uuid,offer_version=dict(type='integer',minimum=1),source_run_id=uuid,answer_hash=string(64),query=ref('WebQuery'),policy_sha256=string(64))
    keep=obj(keep_id=uuid,state=dict(enum=['pending_capture']),fetch_request_id=nullable(uuid),error=nullable(ref('Error')))
    api=obj(**{k:uuid for k in ('conversation_id','report_id','offer_id','client_request_id')},offer_version=dict(type='integer',minimum=1))
    definitions=dict(WebQuery=query,SearchAdmission=admission,Lead=lead,Usage=usage,Error=error,SearchReceipt=receipt,Offer=offer,KeepReceipt=keep,SearchRequest=api,
        KeepRequest=obj(**{k:uuid for k in ('conversation_id','report_id','lead_id','client_request_id')}))
    definitions['SearchView']=obj(offer=ref('Offer'),attempts=dict(type='array',items=ref('SearchReceipt'),maxItems=1),
        budget=obj(provider=dict(enum=['tavily','duckduckgo']),call_credits=integer,campaign_searches_remaining=integer,
                   session_remaining=integer,campaign_remaining=integer,reserved_credits=integer),
        availability=dict(enum=['available','key_missing','budget_reached','unavailable']),
        keeps=dict(type='array',items=obj(**keep['properties'],lead_id=uuid),maxItems=5))
    schema=dict(receipt,**{'$schema':'https://json-schema.org/draft/2020-12/schema','$id':BASE+'schema/web-search.schema.json','title':'WebSearchReceipt','$defs':definitions})
    write('contracts/schema/web-search.schema.json',schema)
    for suffix,value in [('model',query),('host',obj(arguments=ref('WebQuery'),context=ref('SearchAdmission')))]:
        write(f'contracts/tools/web_search.{suffix}.schema.json',dict(value,**{'$schema':schema['$schema'],'$id':BASE+f'tools/web_search.{suffix}.schema.json','title':'WebSearch'+suffix.title()}))
    profiles=read('contracts/tools/profiles.json');profiles['web']=['web_search'];profiles['servers']['web_search']='rail-web';write('contracts/tools/profiles.json',profiles)
    for name in ('answer','stream-client'):
        value=read(f'contracts/schema/{name}.schema.json')
        def walk(v):
            if isinstance(v,dict):
                if 'fetch_source' in v.get('enum',[]) and 'search_web' not in v['enum']:v['enum'].append('search_web')
                for x in v.values():walk(x)
            if isinstance(v,list):
                for x in v:walk(x)
        walk(value);write(f'contracts/schema/{name}.schema.json',value)
    manifest=read('contracts/examples/manifest.json')
    ident='00000000-0000-4000-8000-000000000001'
    q=dict(query='Austria rail freight 2008 2009',preferred_domains=['ec.europa.eu'],start_date=None,end_date=None)
    a={k:ident for k in ('workspace_id','user_id','conversation_id','report_id','offer_id','client_request_id')}|dict(offer_version=1,deadline_at='2026-11-18T00:00:00Z')
    r=dict(attempt_id=ident,status='empty',leads=[],usage=dict(reserved_credits=2,reported_credits=2,usage_known=True,latency_ms=10,provider_result_count=0,result_count=0,rejected_count=0),error=None)
    for name,filename,instance in [('receipt','schema/web-search.schema.json',r),('query','tools/web_search.model.schema.json',q),('host','tools/web_search.host.schema.json',dict(arguments=q,context=a))]:
        value=dict(name='web-search.'+name,schema=filename,instance=instance,valid=True)
        existing=next((e for e in manifest['examples'] if e['name']==value['name']),None)
        if existing is None:manifest['examples'].append(value)
        else:existing.update(value)
    write('contracts/examples/manifest.json',manifest)
    tables={
      'conv.web_offer':(['workspace_id','offer_id'],obj(workspace_id=uuid,conversation_id=uuid,report_id=uuid,offer_id=uuid,offer_version=integer,source_run_id=uuid,answer_hash=string(64),query=ref('WebQuery'),policy_sha256=string(64),created_at=string())),
      'ops.external_call':(['workspace_id','attempt_id'],obj(**{k:uuid for k in ('workspace_id','conversation_id','offer_id','attempt_id','client_request_id')},offer_version=integer,request_hash=string(64),campaign_id=string(100),provider=dict(enum=['tavily','duckduckgo']),reserved_credits=integer,dispatch_commit_at=string())),
      'ops.external_call_result':(['workspace_id','attempt_id','revision'],obj(workspace_id=uuid,attempt_id=uuid,revision=integer,receipt=ref('SearchReceipt'),provider_request_id=nullable(string(200)),created_at=string())),
      'conv.web_lead':(['workspace_id','lead_id'],obj(**{k:uuid for k in ('workspace_id','conversation_id','attempt_id','lead_id')},lead=ref('Lead'),created_at=string())),
      'acq.web_keep':(['workspace_id','keep_id'],obj(**{k:uuid for k in ('workspace_id','conversation_id','lead_id','keep_id','client_request_id')},state=dict(const='pending_capture'),fetch_request_id=nullable(uuid),created_at=string()))}
    writers=read('contracts/schema/writers.schema.json');keys=read('contracts/table-keys.json');migrations=read('contracts/migrations.json')
    for table,(key,definition) in tables.items():
        if table not in writers['$defs']:
            writers['oneOf'].append(obj(table=dict(const=table),record=dict(type='null'),row={'$ref':BASE+'schema/writers.schema.json#/$defs/'+table}))
            keys['tables'].append(dict(table=table,key=key,record_kind=None))
            migrations['business_table_count']+=1;migrations['schema_table_counts'][table.split('.')[0]]+=1
        writers['$defs'][table]=definition|{'x-key':key}
        next(e for e in keys['tables'] if e['table']==table).setdefault('record_kind',None)
        next(e for e in keys['tables'] if e['table']==table).setdefault('schema',BASE+'schema/writers.schema.json#/$defs/'+table)
    write('contracts/schema/writers.schema.json',writers);write('contracts/table-keys.json',keys)
    candidates=list((ROOT/'db/migrations').glob('*_web_search.sql'))
    if len(candidates)!=1:raise ValueError('Expected exactly one web-search migration')
    filename=candidates[0].name
    if not any(e['file']==filename for e in migrations['migrations']): migrations['migrations'].append(dict(file=filename,owner='WS'))
    write('contracts/migrations.json',migrations)
    lock=read('contracts/migrations.lock.json')
    entry=next((e for e in lock['migrations'] if e['file']==filename),None)
    if entry is None:
        entry=dict(file=filename);lock['migrations'].append(entry)
    entry['sha256']=hashlib.sha256((ROOT/'db/migrations'/filename).read_bytes()).hexdigest()
    write('contracts/migrations.lock.json',lock)
    ownership=read('contracts/ownership.json')
    for path,kind in [('src/railway_engine/tools/web','tree'),('tests/engine/WS','tree'),('tests/fixtures/WS','tree'),('db/migrations/'+filename,'file'),('config/web-search','tree')]:
        if not any(e['path']==path for e in ownership['paths']):ownership['paths'].append(dict(path=path,kind=kind,owner='WS'))
    write('contracts/ownership.json',ownership)
    endpoints=read('contracts/endpoints.json')
    for method,path in [('POST','/api/web-search'),('POST','/api/web-search/keep'),('GET','/api/web-search/offers/{offer_id}')]:
        if not any(e['path']==path for e in endpoints['routes']):endpoints['routes'].append(dict(method=method,path=path,owner='WS'))
    write('contracts/endpoints.json',endpoints)
    roles=read('config/roles.yaml');roles['external_search']=dict(campaign_id='web-search-2026-11',session_searches=3,campaign_credits=50,call_credits=2,concurrency=1)
    write('config/roles.yaml',roles)

if __name__=='__main__':main()
