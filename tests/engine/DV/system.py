"""Host driver for the isolated b-docs stack; no secret files or hosted calls."""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess

ROOT=Path(__file__).resolve().parents[3]


def configuration(args):
    if args.project!='b-docs':raise ValueError('Only the assigned project is allowed')
    marker=Path.home()/'t9/README.md'
    if not marker.is_file():raise ValueError('T9 is required')
    data=Path.home()/'t9/<user>/data/RAILWAY/b-docs';data.mkdir(parents=True,exist_ok=True)
    args.output.mkdir(parents=True,exist_ok=True)
    cfg=json.loads(args.config.read_text())
    loadcfg=dict(cfg,capture_manifest='/captures.json',source_root='/drive/<user>/data/RAILWAY/eng-b/raw',
        raw_root='/drive/<user>/data/RAILWAY/raw',output_dir='/data')
    (data/'load-config.json').write_text(json.dumps(loadcfg)+'\n')
    env={**os.environ, 'RAIL_DOCS_WORKTREE':str(ROOT),'RAIL_DOCS_DATA':str(data),'RAIL_DOCS_EVIDENCE':str(args.output),
        'RAIL_DOCS_CAPTURE_MANIFEST':cfg['capture_manifest'],'COMPOSE_PROJECT_NAME':'b-docs','RAIL_LANE':'b-docs','RAIL_LIFECYCLE':'system',
        'RAIL_POSTGRES_PORT':str(args.db_port),'RAIL_WEB_PORT':str(args.web_port),'RAIL_POSTGRES_HOST_AUTH_METHOD':'trust',
        'RAIL_POSTGRES_PASSWORD':'','RAIL_MODEL_PROFILE':'scripted','RAIL_PUBLIC_ORIGIN':f'http://host.docker.internal:{args.web_port}',
        'RAIL_RUNTIME_IMAGE':'b-demo-runtime:inputs-46b87fe417253b473c3f25881664e0a88b452da1fc245fc85f1bc217e4a38b09',
        'RAIL_DOCUMENT_IMAGE':'b-demo-document:inputs-7ebd798a6332b1c238e1497cbf911356233403291a9903c19ee2d43efc623bc8',
        'RAIL_WEB_IMAGE':'railway-engine-web:local','RAIL_RAW_ROOT':cfg['raw_root'],
        'RAIL_EXTERNAL_DRIVE_MARKER':str(marker),'RAIL_OUTPUT_ROOT':str(data/'output'),'RAIL_RUNTIME':'engine',
        'RAIL_MODEL_QUALIFICATION':'/data/scripted-qualification.json','RAIL_MODEL_NOTICE':'Scripted document transport · no real model call',
        'RAIL_DOCS_SCRIPT_DELAY':str(args.script_delay),'RAIL_DEMO_SCRIPTED_PROVIDER':'1','RAIL_HOSTED_ENV_FILE':'/dev/null','RAIL_COURSE_ENV_FILE':'/dev/null',
        'RAIL_CONTAINER_HOSTED_ENV_FILE':'','RAIL_CONTAINER_COURSE_ENV_FILE':'',
        'RAIL_MODEL_BUDGET_SCOPE':'b-docs-scripted','RAIL_MODEL_SCOPE_CAP_MICRO_USD':'100000','RAIL_MODEL_RUN_CAP_MICRO_USD':'20000'}
    (data/'output').mkdir(exist_ok=True)
    (data/'missing').mkdir(exist_ok=True)
    for key,role in [('MIGRATOR','rail_migrator'),('API','lane_api'),('AGENT','lane_agent'),('EVIDENCE','lane_evidence'),('WORKSPACE','lane_workspace')]:
        env['RAIL_'+key+'_DATABASE_URL']=f'postgresql://{role}@database:5432/railway'
    for key in list(env):
        if key.endswith('_API_KEY'):env.pop(key)
    scope=args.output/'system-scope.json'
    if scope.exists():
        d=json.loads(scope.read_text());env.update(RAIL_DEMO_WORKSPACE_ID=d['workspace_id'],RAIL_DEMO_USER_ID=d['user_id'],RAIL_MODEL_SOURCE_ID=d['source_id'])
    return env


def main():
    p=argparse.ArgumentParser();p.add_argument('action',choices=['start','prepare','serve','browser','restart','missing','restore','stop','logs'])
    p.add_argument('--project',default='b-docs');p.add_argument('--config',type=Path,default=ROOT/'config/documents/demo.json')
    p.add_argument('--output',type=Path,required=True);p.add_argument('--db-port',type=int,default=55464);p.add_argument('--web-port',type=int,default=3464)
    p.add_argument('--case',default='normal');p.add_argument('--script-delay',type=float,default=0)
    args=p.parse_args();env=configuration(args)
    base=['docker','compose','--env-file','/dev/null','-p','b-docs','--profile','system','-f',str(ROOT/'compose.yaml'),'-f',str(ROOT/'tests/engine/DV/compose.system.yaml')]
    def run(*command):subprocess.run(base+list(command),cwd=ROOT,env=env,check=True)
    if args.action=='start':
        for port in (args.db_port,args.web_port):
            with socket.socket() as s:s.bind(('127.0.0.1',port))
        run('up','-d','--no-build','--no-deps','--wait','database')
        run('run','--rm','--no-deps','extension-probe');run('run','--rm','--no-deps','migrate')
        run('run','--rm','--no-deps','loader')
        env.update(configuration(args))
        run('up','-d','--no-build','--no-deps','--wait','--wait-timeout','120','rail-evidence','rail-workspace','api','web')
        (args.output/'ports.json').write_text(json.dumps(dict(project='b-docs',database=args.db_port,web=args.web_port))+'\n')
    elif args.action=='prepare':
        run('up','-d','--no-build','--no-deps','--wait','database')
        run('run','--rm','--no-deps','loader')
    elif args.action=='serve':run('up','-d','--no-build','--no-deps','--wait','--wait-timeout','120','rail-evidence','rail-workspace','api','web')
    elif args.action=='browser':run('run','--rm','--no-deps','browser','python','tests/engine/DV/browser_smoke.py',
        '--base-url',f'http://host.docker.internal:{args.web_port}','--output','/evidence','--media','/data/screenshots','--case',args.case)
    elif args.action in ('missing','restore'):
        env['RAIL_DOCS_API_RAW_ROOT']='/root/t9/b-docs/missing' if args.action=='missing' else '/root/t9/raw'
        run('up','-d','--no-build','--no-deps','--wait','api')
    elif args.action=='restart':
        run('restart','api')
        run('up','-d','--no-build','--no-deps','--wait','api')
    elif args.action=='logs':run('logs','--tail','30','api','rail-evidence','rail-workspace','web')
    else:run('down','--volumes','--remove-orphans')


if __name__=='__main__':main()
