"""Isolated b-fetch proof; image identities and mounted source are separate pins."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import socket
import subprocess

ROOT = Path(__file__).resolve().parents[3]


def configuration(args):
    if (args.project,args.db_port,args.web_port)!=('b-fetch',55502,3502):
        raise ValueError('Only the assigned fetch project and ports are allowed')
    marker=Path.home()/'t9/README.md'
    if not marker.is_file():
        raise ValueError('T9 is required')
    args.evidence.mkdir(parents=True,exist_ok=True)
    data=Path.home()/'t9/<user>/data/RAILWAY/b-fetch'
    for part in ('raw','output','screenshots'):
        (data/part).mkdir(parents=True,exist_ok=True)
    image_set=json.loads(args.images.read_text())
    env={k:v for k,v in os.environ.items() if k in {'PATH','HOME','TMPDIR','DOCKER_HOST','DOCKER_CONTEXT'}}
    env.update(COMPOSE_PROJECT_NAME='b-fetch',RAIL_LANE='b-fetch',RAIL_LIFECYCLE='system',
        RAIL_FETCH_WORKTREE=str(ROOT),RAIL_POSTGRES_PORT='55502',RAIL_WEB_PORT='3502',
        RAIL_FETCH_EVIDENCE=str(args.evidence.resolve()),
        RAIL_POSTGRES_HOST_AUTH_METHOD='trust',RAIL_POSTGRES_PASSWORD='',
        RAIL_MODEL_PROFILE='scripted',RAIL_DEMO_SCRIPTED_PROVIDER='1',RAIL_RUNTIME='engine',
        RAIL_PUBLIC_ORIGIN='http://localhost:3502',RAIL_JOB_BACKEND='thin-ledger',
        RAIL_EXTERNAL_DRIVE_MARKER=str(marker),RAIL_RAW_ROOT=str(data/'raw'),RAIL_OUTPUT_ROOT=str(data/'output'),
        RAIL_RUNTIME_IMAGE=image_set['runtime']['ref'],RAIL_DOCUMENT_IMAGE=image_set['document']['ref'],RAIL_WEB_IMAGE=image_set['web']['ref'])
    for key,user in [('MIGRATOR','rail_migrator'),('API','lane_api'),('AGENT','lane_agent'),('EVIDENCE','lane_evidence'),('WEB_SEARCH','lane_web'),
                     ('WORKSPACE','lane_workspace'),('FETCH','lane_fetch'),('JOB','lane_jobs'),('ACQ_WORKER','lane_acquisition'),
                     ('DOC_WORKER','lane_documents'),('ADMIN_RO','lane_metadata')]:
        env['RAIL_'+key+'_DATABASE_URL']=f'postgresql://{user}@database:5432/railway'
    scope=args.evidence/'system-scope.json'
    if scope.exists():
        value=json.loads(scope.read_text())
        env.update(RAIL_DEMO_WORKSPACE_ID=value['workspace_id'],RAIL_DEMO_USER_ID=value['user_id'],RAIL_MODEL_SOURCE_ID=value['source_id'])
    return env,data


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('action',choices=['start','migrate','serve','pause-fetch','resume-fetch','pause-parser','resume-parser','restart-api','stop','logs','prepare','seed','http-smoke'])
    parser.add_argument('--project',default='b-fetch');parser.add_argument('--db-port',type=int,default=55502)
    parser.add_argument('--web-port',type=int,default=3502);parser.add_argument('--evidence',type=Path,required=True)
    parser.add_argument('--images',type=Path,required=True)
    parser.add_argument('--planner-proof',action='store_true')
    args=parser.parse_args();env,data=configuration(args)
    command=['docker','compose','--env-file','/dev/null','-p','b-fetch','--profile','system',
             '-f',str(ROOT/'compose.yaml'),'-f',str(ROOT/'tests/engine/JS/compose.fetch.yaml')]
    if args.planner_proof:command+=['-f',str(ROOT/'tests/engine/JS/compose.fetch-planner.yaml')]
    def run(*tail):
        subprocess.run(command+list(tail),env=env,cwd=ROOT,check=True)
    if args.action=='start':
        for port in (args.db_port,args.web_port):
            with socket.socket() as sock:sock.bind(('127.0.0.1',port))
        for item in json.loads(args.images.read_text()).values():
            if not isinstance(item,dict) or 'ref' not in item:continue
            actual=subprocess.check_output(['docker','image','inspect','--format','{{.Id}}',item['ref']],text=True).strip()
            if actual!=item['id']:raise ValueError('Image identity changed')
        run('up','-d','--no-build','--no-deps','--wait','database')
        run('run','--rm','--no-deps','extension-probe')
        run('run','--rm','--no-deps','migrate')
    elif args.action=='migrate':
        run('run','--rm','--no-deps','migrate')
    elif args.action=='prepare':
        from railway_engine.api.stream.bootstrap import host_url,provision
        local={key:host_url(value,'55502') if key.endswith('_DATABASE_URL') else value for key,value in env.items()}
        provision(local)
        run('run','--rm','--no-deps','jobs-setup')
    elif args.action=='seed':
        if args.planner_proof:
            from tests.engine.JS.fetch_planner_server import prepare
            prepare(args.evidence,data)
        else:seed(args.evidence)
    elif args.action=='http-smoke':
        http_smoke(args.evidence)
    elif args.action=='serve':
        from railway_engine.api.stream.bootstrap import SERVICES
        run('up','-d','--no-build','--no-deps','--wait','--wait-timeout','150',*SERVICES)
    elif args.action=='pause-parser':run('stop','worker-doc-express')
    elif args.action=='pause-fetch':run('stop','worker-net-express')
    elif args.action=='resume-fetch':run('up','-d','--no-build','--no-deps','--wait','worker-net-express')
    elif args.action=='resume-parser':run('up','-d','--no-build','--no-deps','--wait','worker-doc-express')
    elif args.action=='restart-api':
        run('restart','api')
        run('up','-d','--no-build','--no-deps','--wait','--wait-timeout','45','api')
    elif args.action=='logs':run('logs','--tail','40','api','worker-net-express','worker-doc-express','web')
    elif args.action=='stop':run('down','--volumes','--remove-orphans')


def seed(evidence):
    from datetime import UTC,datetime,timedelta
    from uuid import uuid4
    from psycopg.types.json import Jsonb
    from railway_engine.jobs import Jobs
    from tests.engine.JS.fetch_fixtures import publish_offer
    jobs=Jobs('postgresql://rail_migrator@127.0.0.1:55502/railway',backend='thin-ledger')
    with jobs.connection() as db:
        scope=dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()['id']),
            user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()['id']))
        link=db.execute("SELECT link_id,locator FROM acq.link_ref WHERE locator->>'seed_id'='koralm-grant-fiche'").fetchone()
        boot=db.execute('SELECT conv.stream_bootstrap(%s,%s) AS value',
            (Jsonb(scope),Jsonb(dict(client_request_id=str(uuid4()),title='Synthetic fetch intent · real public source')))).fetchone()['value']
        request=dict(**boot,client_request_id=str(uuid4()),message=dict(id=str(uuid4()),
            text='Synthetic offer transport proof; fetch the held Koralm public grant fiche.'),selection=[],answer_to=None)
        admission=db.execute('SELECT conv.stream_admit(%s,%s,%s) AS value',
            (Jsonb(scope),Jsonb(request),datetime.now(UTC)+timedelta(seconds=45))).fetchone()['value']
    offer=publish_offer(jobs,admission['context'],boot['report_id'],str(link['link_id']))
    value=scope|boot|dict(source_id=link['locator']['source_id'],offer=offer,origin_run_id=admission['run_id'],
        note='Synthetic compiled Ask intent, public source bytes fetched by the real gateway. Does not close D7 without production presentation.')
    (evidence/'system-scope.json').write_text(json.dumps(value,indent=2)+'\n')
    print(json.dumps(dict(report_id=boot['report_id'],offer_id=offer['offer_id'],synthetic_intent=True)))


def http_smoke(evidence):
    from uuid import uuid4
    import httpx
    import psycopg
    scope=json.loads((evidence/'system-scope.json').read_text());origin='http://localhost:3502'
    body=dict(conversation_id=scope['conversation_id'],offer_id=scope['offer']['offer_id'],request_id=str(uuid4()))
    records=[]
    with httpx.Client(base_url=origin,timeout=15,trust_env=False) as client:
        response=client.get('/api/fetch/offers/'+body['offer_id'],params=dict(conversation_id=body['conversation_id']))
        assert response.status_code==200 and response.json()=={'status':None},response.text
        records.append(dict(case='reopen-unrequested',status=response.status_code))
        for name,payload,headers,expected in [
            ('free-url',body|{'url':'https://public.example/unoffered'},dict(origin=origin),400),
            ('unknown-offer',body|{'offer_id':str(uuid4())},dict(origin=origin),404),
            ('wrong-origin',body,dict(origin='https://untrusted.example'),403)]:
            response=client.post('/api/fetch',json=payload,headers=headers)
            assert response.status_code==expected,(name,response.text)
            assert response.headers['cache-control']=='private, no-store'
            records.append(dict(case=name,status=response.status_code))
        response=client.post('/api/fetch',content=' '*8193,headers=dict(origin=origin))
        assert response.status_code==413
        records.append(dict(case='oversized',status=413))
    with psycopg.connect('postgresql://rail_migrator@127.0.0.1:55502/railway') as db:
        assert db.execute('SELECT count(*) FROM acq.fetch_request WHERE workspace_id=%s',(scope['workspace_id'],)).fetchone()[0]==0
        assert db.execute('SELECT count(*) FROM ops.model_call WHERE workspace_id=%s',(scope['workspace_id'],)).fetchone()[0]==0
    (evidence/'smoke-http.json').write_text(json.dumps(records,indent=2)+'\n')
    print('PASS: known offer lookup; unknown offer, free URL, wrong origin and oversized body rejected; zero jobs/model rows')


if __name__=='__main__':main()
