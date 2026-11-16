"""Docker acceptance driver. Synthetic mechanics and public source evidence stay distinct."""
import argparse
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import UUID, uuid4

ROOT = Path(__file__).resolve().parents[3]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
import psycopg
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb
from railway_engine.jobs import JobContext, Jobs
from railway_engine.jobs.bootstrap import setup
from railway_engine.jobs.worker import Worker

FACTORY = 'railway_engine.jobs.components:handler_context'


def identity(jobs):
    with jobs.connection() as db:
        ws = db.execute("INSERT INTO app.workspace(slug,name,kind) VALUES (%s,'JS smoke','test') RETURNING id", ('js_'+uuid4().hex,)).fetchone()['id']
        user = db.execute("INSERT INTO app.user_account(display_name,platform_role) VALUES ('JS smoke actor','admin') RETURNING id").fetchone()['id']
    return JobContext(ws,uuid4(),user)


@contextmanager
def scoped_environment(jobs, host=None):
    roles = {'JOB':'job_runner','ACQ_WORKER':'rail_worker_acq','DOC_WORKER':'rail_worker_doc',
             'REVIEW_WORKER':'rail_worker_review','FETCH':'rail_fetch_host','ADMIN_RO':'admin_ro'}
    names=[]; values={}
    with jobs.connection() as db:
        for key,group in roles.items():
            name='js_'+uuid4().hex
            db.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT').format(sql.Identifier(name)))
            db.execute(sql.SQL('GRANT {} TO {} WITH INHERIT TRUE').format(sql.Identifier(group),sql.Identifier(name)))
            db.execute(sql.SQL('GRANT CONNECT ON DATABASE {} TO {}').format(sql.Identifier(db.info.dbname),sql.Identifier(name)))
            names.append(name)
            values['RAIL_'+key+'_DATABASE_URL']=make_conninfo(jobs.dsn,user=name,**({'host':host} if host else {}))
    try:
        yield values
    finally:
        with jobs.connection() as db:
            for name in names:
                db.execute(sql.SQL('DROP OWNED BY {}').format(sql.Identifier(name)))
                db.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(name)))


def intake(jobs, ctx, bad=None):
    from railway_engine.review import Review
    from railway_engine.storage import Storage
    examples=json.loads((ROOT/'contracts/examples/manifest.json').read_text())['examples']
    case=next(x['instance'] for x in examples if x['schema']=='schema/golden-case.schema.json' and x['valid'])
    case.update(case_id='synthetic-'+uuid4().hex,pool='dev',case_version=1,frozen_version=None,human_confirmed=False,confirmed_by=None,confirmed_at=None)
    with jobs.connection() as db:
        api=Review(db,actor_id=ctx.user_id,workspace_id=ctx.workspace_id)
        item=api.create_item('label.case',{'kind':'cases','data':case})
        items=[item]
        if bad=='partial':
            case=dict(case,case_id='synthetic-'+uuid4().hex)
            items.append(api.create_item('label.case',{'kind':'cases','data':case}))
        bundle=api.bundle(items,assignee=str(ctx.user_id),mode='blind')
    returned={'schema_version':'railway-label-return-v1','bundle_sha256':bundle['bundle_sha256'],
        'labeller':bundle['assignee'],'exported_utc':'2026-11-17T12:00:00Z','sessions':[{
        'kind':'cases','input_sha256':bundle['bundle_sha256'],'labels':[{
        'item_id':item,'revision':1,'label':'confirmed','unsure_reason':None,'related_kind':None,
        'note':'Synthetic smoke','evidence_opened':[],'time_spent_ms':1000,'blind':True,
        'confirmation':'correct','human_confirmed':True}]}], 'conflicts':[]}
    if bad=='wrong_bundle': returned['bundle_sha256']='b'*64
    data=json.dumps(returned).encode()
    if bad=='empty': data=b''
    if bad=='invalid': data=b'not json'
    if bad=='oversize': data=b' '*(20*1024*1024+1)
    sha=hashlib.sha256(data).hexdigest()
    payload={'bundle_sha256':bundle['bundle_sha256'],'return_artifact_sha':sha}
    if bad=='wrong_actor':
        with jobs.connection() as db:
            other=db.execute("INSERT INTO app.user_account(display_name,platform_role) VALUES ('Wrong synthetic actor','reviewer') RETURNING id").fetchone()['id']
        ctx=replace(ctx,user_id=other)
    run=jobs.submit('review.intake@1',payload,'admin',context=ctx)['run_id']
    with jobs.connection() as db:
        source=db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()['id']
        Storage(os.environ['RAIL_RAW_ROOT'],db).put(io.BytesIO(data),dict(source_id=str(source),artifact_class='upload',durability='unique_derived',retention_class='unique_derived',run_id=str(run),media_type='application/json'))
    worker=Worker(Jobs(os.environ['RAIL_JOB_DATABASE_URL']),lanes=['cpu'],queue_keys=['review.admin'],context_factory=FACTORY)
    previous=os.environ['RAIL_REVIEW_WORKER_DATABASE_URL']
    if bad=='wrong_role':os.environ['RAIL_REVIEW_WORKER_DATABASE_URL']=os.environ['RAIL_JOB_DATABASE_URL']
    try:
        assert worker.run_once()
    finally:
        os.environ['RAIL_REVIEW_WORKER_DATABASE_URL']=previous
    result=jobs.wait(run,0,context=ctx)
    with jobs.connection() as db:
        verdicts=db.execute('SELECT count(*) AS n FROM review.verdict WHERE item_id=%s',(item,)).fetchone()['n']
        audits=db.execute("SELECT count(*) AS n FROM ops.admin_action WHERE action='storage.access' AND target_id=%s",(sha,)).fetchone()['n']
    if bad in ('empty','invalid','oversize','wrong_bundle','wrong_actor','wrong_role'):
        assert result['status']=='failed' and verdicts==0, result
    elif bad=='partial':
        assert result['status']=='succeeded' and verdicts==1, result
        with jobs.connection() as db:
            assert db.execute('SELECT count(*) AS n FROM review.verdict WHERE item_id=%s',(items[1],)).fetchone()['n']==0
    else:
        assert result['status']=='succeeded' and verdicts==1 and audits>0, result
        assert jobs.submit('review.intake@1',payload,'admin',context=ctx)['duplicate_of']==run
        assert not worker.run_once()
    return {'run_id':str(run),'status':result['status'],'verdicts':verdicts,'storage_audits':audits,'case':bad or 'valid'}


def health(jobs, ctx):
    from railway_engine.jobs.health import check,write_stamp,STAMP
    worker=subprocess.Popen([sys.executable,'-m','railway_engine','component','jobs','worker','--lanes','net','--queues','net'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        until=time.monotonic()+10
        while time.monotonic()<until and not STAMP.exists(): time.sleep(.1)
        assert check(jobs)['status']=='ready'
        value=json.loads(STAMP.read_text());value['updated_at']-=80;STAMP.write_text(json.dumps(value))
        assert check(jobs)['status']=='unhealthy'
    finally:
        worker.terminate();worker.wait(timeout=5)
    reaper=subprocess.Popen([sys.executable,'-m','railway_engine','component','jobs','reaper'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        time.sleep(1)
        assert check(jobs)['status']=='ready'
    finally:
        reaper.terminate();reaper.wait(timeout=5)
    write_stamp('reaper',[])
    started=time.monotonic()
    assert check(Jobs('postgresql://invalid@127.0.0.1:1/missing'))['status']=='unhealthy'
    assert time.monotonic()-started<3.5
    return {'worker':'ready','reaper':'ready','stale':'unhealthy','unreachable':'unhealthy','stop':'bounded'}


def slow_publish(ctx, payload):
    def write(db):
        db.execute('INSERT INTO public.js_kill_effect(id) VALUES (%s)', (ctx.claim.run['root_run_id'],))
        if db.execute('SELECT 1 FROM public.js_pause').fetchone():
            db.execute('SELECT pg_sleep(30) /* js-kill */')
    return ctx.publish({'discovered':1}, write)


def killed_publisher(jobs,ctx):
    from railway_engine.jobs.bootstrap import manifests
    manifest=dict(next(m for m in manifests() if m['processor_key']=='acq.discover@1'))
    manifest.update(processor_key='js.kill@1',owner_role='doc_writer',lane='cpu',queue_key='js.kill',handler='smoke:slow_publish',network='none')
    jobs.register(manifest)
    with jobs.connection() as db:
        db.execute('CREATE TABLE public.js_kill_effect(id uuid PRIMARY KEY)')
        db.execute('CREATE TABLE public.js_pause(value integer)')
        db.execute('INSERT INTO public.js_pause VALUES (1)')
        db.execute('GRANT USAGE ON SCHEMA public TO doc_writer')
        db.execute('GRANT SELECT ON public.js_pause TO doc_writer')
        db.execute('GRANT INSERT ON public.js_kill_effect TO doc_writer')
    run=jobs.submit('js.kill@1',{'source_id':str(uuid4()),'window':uuid4().hex},'admin',context=ctx)['run_id']
    command=[sys.executable,'-m','railway_engine','component','jobs','worker','--lanes','cpu','--queues','js.kill']
    env=dict(os.environ, PYTHONPATH=str(Path(__file__).parent)+os.pathsep+os.environ.get('PYTHONPATH',''))
    worker=subprocess.Popen(command,env=env,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
    try:
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            with jobs.connection() as db:
                sleeping=db.execute("SELECT count(*) AS n FROM pg_stat_activity WHERE datname=current_database() AND query LIKE 'SELECT pg_sleep(30) /* js-kill */' AND state='active'").fetchone()['n']
            if sleeping: break
            time.sleep(.05)
        assert sleeping, 'child never entered fenced publication'
        with jobs.connection() as db:
            assert db.execute('SELECT count(*) AS n FROM public.js_kill_effect').fetchone()['n']==0
        stopped=time.monotonic();worker.terminate();worker.wait(timeout=5)
        stop_elapsed=time.monotonic()-stopped
        assert stop_elapsed<5
    finally:
        if worker.poll() is None: worker.kill();worker.wait()
    with jobs.connection() as db:
        assert db.execute('SELECT count(*) AS n FROM public.js_kill_effect').fetchone()['n']==0
        db.execute('DELETE FROM public.js_pause')
        db.execute("UPDATE ops.run SET lease_expires_at=now()-interval '1 second' WHERE id=%s",(run,))
    runner=Jobs(os.environ['RAIL_JOB_DATABASE_URL']);runner.reap()
    subprocess.run(command+['--once'],env=env,check=True,timeout=10)
    with jobs.connection() as db:
        assert db.execute('SELECT count(*) AS n FROM public.js_kill_effect').fetchone()['n']==1
    events=runner.events(ctx,root_run_id=run)
    assert len({e['seq'] for e in events})==len(events)
    return {'run_id':str(run),'rollback':True,'effects_after_retry':1,'stop_seconds':round(stop_elapsed,3)}


def recovery(jobs, ctx):
    payload={'source_id':str(uuid4()),'window':uuid4().hex}
    run=jobs.submit('acq.discover@1',payload,'admin',context=ctx)['run_id']
    runner=Jobs(os.environ['RAIL_JOB_DATABASE_URL'])
    claim=runner.claim('killed-child',lanes=['net'],queue_keys=['net'])
    attempt=uuid4()
    with jobs.connection() as db:
        db.execute("INSERT INTO ops.admin_action(workspace_id,action,target_kind,target_id,request_id,params,result) VALUES (%s,'model_attempt_started','model_call',%s,%s,%s,'{\"admitted\":true}')",(ctx.workspace_id,str(attempt),attempt,Jsonb({'run_ref':{'kind':'job','run_id':str(run)}})))
        db.execute("UPDATE ops.run SET lease_expires_at=now()-interval '1 second' WHERE id=%s",(run,))
    runner.reap();runner.reap();runner.release_held()
    assert runner.wait(run,0,context=ctx)['status']=='held'
    assert runner.retry(run,context=replace(ctx,request_id=uuid4()))==run
    from railway_engine.jobs import LeaseLost
    try:
        with runner.publication(claim): pass
    except LeaseLost: pass
    else: raise AssertionError('stale publication succeeded')
    events=runner.events(ctx,root_run_id=run)
    assert [e['kind'] for e in events]==['queued','started','held']
    return {'run_id':str(run),'status':'held','stale_publication':'fenced','events':[e['kind'] for e in events],'provider_calls':0,'kill_restart':killed_publisher(jobs,replace(ctx,request_id=uuid4()))}


def unsafe(jobs,ctx):
    from railway_engine.acquisition.requests import FetchService
    api=FetchService(Jobs(os.environ['RAIL_FETCH_DATABASE_URL']),runner_verified=True,resolver=lambda h,p:['127.0.0.1'])
    unknown=api.request_fetch(uuid4(),'read_page',context=ctx)
    with jobs.connection() as db:
        link=db.execute("INSERT INTO acq.link_ref(url,host,origin) VALUES ('http://private.example/file','private.example','registry_candidate') RETURNING link_id").fetchone()['link_id']
    private=api.request_fetch(link,'read_page',context=ctx)
    assert unknown['status']==private['status']=='refused'
    return {'unknown':unknown['refusal_code'],'private':private['refusal_code'],'network_requests':0}


def source(jobs,ctx,parse_document=True,diagnose=False,expect_text=True):
    import yaml
    from railway_engine.acquisition.requests import FetchService
    doc=next(d for d in yaml.safe_load((ROOT/'config/sources/documents.yaml').read_text())['documents'] if d['id']=='koralm-grant-fiche')
    from urllib.parse import urlsplit
    with jobs.connection() as db:
        lid=db.execute("SELECT link_id FROM acq.link_ref WHERE locator->>'seed_id'='koralm-grant-fiche'").fetchone()['link_id']
    api=FetchService(Jobs(os.environ['RAIL_FETCH_DATABASE_URL']),runner_verified=True)
    request=api.request_fetch(lid,'read_page',context=ctx,page_hint=1)
    assert request['status']=='accepted',request
    states=[api.fetch_status(request['request_id'],context=ctx)['status']]
    runner=Jobs(os.environ['RAIL_JOB_DATABASE_URL'])
    net=Worker(runner,lanes=['net'],queue_keys=['net'],min_priority=100,context_factory=FACTORY)
    if diagnose:
        from railway_engine.jobs.components import handler_context
        from railway_engine.jobs.registry import handler_for
        claim=runner.claim('diagnostic',lanes=['net'],queue_keys=['net'],min_priority=100)
        with handler_context(runner,claim) as context:
            handler_for(claim.processor)(context,claim.run['payload'])
    else:
        assert net.run_once()
    states.append(api.fetch_status(request['request_id'],context=ctx)['status'])
    parse=Worker(runner,lanes=['doc'],queue_keys=['documents-express'],min_priority=100,context_factory=FACTORY)
    parsed=False
    deadline=time.monotonic()+1000
    while parse_document and time.monotonic()<deadline:
        status=api.fetch_status(request['request_id'],context=ctx)['status']
        if status in ('ready','failed','refused'):
            break
        worked=parse.run_once()
        parsed=worked or parsed
        if not worked:
            time.sleep(.2)
    final=api.fetch_status(request['request_id'],context=ctx)
    states.append(final['status'])
    with jobs.connection() as db:
        runs=db.execute('SELECT id,processor_key,status,error_code,result FROM ops.run WHERE root_run_id=%s ORDER BY queued_at',(UUID(request['root_run_id']),)).fetchall()
        counts=db.execute('SELECT count(*) AS pages FROM doc.page').fetchone()
        passages=db.execute('SELECT count(*) AS passages FROM doc.passage').fetchone()
    duplicate=api.request_fetch(lid,'read_page',context=replace(ctx,request_id=uuid4()),page_hint=1)
    data={'request':request,'states':states,'final':final,'duplicate':duplicate,'runs':runs,'counts':counts|passages,'provider_calls':0,'parse_attempted':parsed}
    # Record failures before asserting: a public-source failure is never replaced by a fixture.
    Path(os.environ['JS_OUT'],'source-chain.json').write_text(json.dumps(data,default=str,indent=2)+'\n')
    if not parse_document:
        assert final['status'] in ('stored','parsing'),data
        return data
    if not expect_text:
        assert final['status']=='failed' and final['error_code']=='NO_READABLE_TEXT',data
        assert data['counts']['passages']==0,data
        return data
    assert final['status']=='ready' and data['counts']['passages']>0,data
    assert duplicate['status']=='duplicate' and duplicate['existing_document_id']==final['document_id']
    assert api.fetch_status(request['request_id'],context=ctx)['document_id']==final['document_id']
    return data


def failed_parse_job(ctx, payload):
    from railway_engine.documents.parse.service import configured_service
    from railway_engine.documents.parse.readers import ReaderUnavailable
    class FailedReader:
        version='synthetic-reader-failure/1'
        def read_page(self, *args):
            raise ReaderUnavailable('injected structural reader failure')
    with configured_service(ctx,payload) as service:
        service.parser.reader=FailedReader()
        return service.run(ctx,payload)


def inside(case,out):
    out.mkdir(parents=True,exist_ok=True)
    if case=='zero-text':
        # Test-only reader failure, using the real PDF and publication pipeline.
        from railway_engine.jobs import bootstrap
        original=bootstrap.manifests
        def manifests():
            items=original()
            for item in items:
                if item['processor_key'].startswith('doc.parse'):
                    item['handler']='smoke:failed_parse_job'
            return items
        bootstrap.manifests=manifests
    jobs=Jobs(os.environ['JS_DATABASE_URL']);setup(jobs);ctx=identity(jobs)
    started=time.monotonic()
    if case=='intake':
        result=[intake(jobs,ctx,bad) for bad in (None,'empty','invalid','wrong_bundle','oversize','partial','wrong_actor','wrong_role')]
    elif case=='zero-text':
        result=source(jobs,ctx,expect_text=False)
    elif case=='diagnose':
        result=source(jobs,ctx,False,True)
    elif case=='capture':
        result=source(jobs,ctx,False)
    else:
        result=globals()[case](jobs,ctx)
    record={'case':case,'elapsed_s':round(time.monotonic()-started,3),'result':result,'spend_micro_usd':0,'provider_calls':0,
        'execution':{'image_revision':os.environ.get('JS_IMAGE_REVISION'),
            'code_revision':os.environ.get('JS_CODE_REVISION'),
            'readonly_source_overlay':os.environ.get('JS_SOURCE_OVERLAY')=='1'}}
    (out/(case+'.json')).write_text(json.dumps(record,default=str,indent=2)+'\n')
    print(json.dumps(record,default=str))


def main():
    p=argparse.ArgumentParser();p.add_argument('--project',default='b-jobs-start');p.add_argument('--out',type=Path,required=True);p.add_argument('--case',choices=['health','intake','recovery','source','unsafe','capture','diagnose','zero-text'],required=True);p.add_argument('--inside',action='store_true');p.add_argument('--overlay-source',action='store_true');a=p.parse_args()
    if a.inside:
        inside(a.case,a.out);return
    from infra.containers.test_support import migrated_test_database
    manifest=json.loads(Path(os.environ['RAIL_IMAGES_MANIFEST']).read_text())
    kind='document' if a.case in ('source','zero-text') else 'runtime'
    image=manifest['images'][kind]['ref']
    a.out.mkdir(parents=True,exist_ok=True)
    raw=Path.home()/'t9/<user>/data/railway/b-jobs-start/raw';raw.mkdir(parents=True,exist_ok=True)
    with migrated_test_database(None,'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        jobs=Jobs(url)
        with scoped_environment(jobs,host='host.docker.internal') as scoped:
            env=os.environ|scoped|{'JS_DATABASE_URL':make_conninfo(url,host='host.docker.internal'),
                'RAIL_RAW_ROOT':'/rail/raw','RAIL_EXTERNAL_DRIVE_MARKER':'/rail/README.md','JS_OUT':'/rail/output',
                'RAIL_JOB_BACKEND':'thin-ledger','RAIL_PARSE_CONFIG':'/app/config/jobs/parse.json','RAIL_TABLES_CONFIG':'/app/config/jobs/tables.json','OMP_NUM_THREADS':'2','TOKENIZERS_PARALLELISM':'false',
                'JS_IMAGE_REVISION':manifest['revision'],
                'JS_CODE_REVISION':subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
                'JS_SOURCE_OVERLAY':'1' if a.overlay_source else '0'}
            args=['docker','run','--rm','--name',a.project+'-'+a.case,'--label','io.railway.repo=railway-bigdata','--label','io.railway.lifecycle=lane','--label','io.railway.lane='+a.project]
            for key in scoped.keys()|{'JS_DATABASE_URL','RAIL_RAW_ROOT','RAIL_EXTERNAL_DRIVE_MARKER','JS_OUT','RAIL_JOB_BACKEND','RAIL_PARSE_CONFIG','RAIL_TABLES_CONFIG','OMP_NUM_THREADS','TOKENIZERS_PARALLELISM','JS_IMAGE_REVISION','JS_CODE_REVISION','JS_SOURCE_OVERLAY'}:
                args+=['-e',key]
            for local,remote in [(ROOT/'config','/app/config'),(ROOT/'contracts','/app/contracts'),(ROOT/'tests/engine/JS','/app/tests/engine/JS'),(Path.home()/'t9/README.md','/rail/README.md')]:
                args+=['-v',str(local)+':'+remote+':ro']
            if a.case=='diagnose' or a.overlay_source:
                args+=['-v',str(ROOT/'src')+':/app/src:ro']
            args+=['-v',str(raw)+':/rail/raw','-v',str(a.out.resolve())+':/rail/output',image,'python','tests/engine/JS/smoke.py','--inside','--case',a.case,'--out','/rail/output']
            subprocess.run(args,env=env,check=True,timeout=1200)

if __name__=='__main__':
    main()
