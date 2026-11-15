"""Own only b-xchain resources. Credentials stay in the process and a mode-600 file."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
PACKET=Path('<home>/work/railway-bigdata/.ship/orchestration/railway-design')


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--case',choices=['scripted','live','refusal','poison-cancel','scope-replay','all'],required=True)
    p.add_argument('--project',default='b-xchain')
    p.add_argument('--postgres-port',type=int,default=55456)
    a=p.parse_args()
    if a.project!='b-xchain' or a.postgres_port!=55456:
        p.error('This lane owns project b-xchain and port 55456 only')
    marker=Path.home()/'t9/README.md'
    if not marker.is_file(): raise RuntimeError('T9 marker missing')
    shared=subprocess.run(['docker','ps','--filter','label=com.docker.compose.project=rail-shared','--format','{{.Status}}'],capture_output=True,text=True,check=True).stdout
    if '(healthy)' not in shared: raise RuntimeError('Shared test server unavailable; never start or stop it here')
    # Explicitly authorized owner file load, only inside the driver's process.
    if a.case in ('live','all') and not os.environ.get('RAIL_HOSTED_API_KEY'):
        credentials=Path.home()/'.config/railway/hosted.env'
        if credentials.is_file() and not os.environ.get('RAIL_SMOKE_CREDENTIALS_LOADED'):
            os.environ['RAIL_SMOKE_CREDENTIALS_LOADED']='1'
            os.execv('/bin/sh',['sh','-c','set -a; . "$1"; set +a; shift; exec "$@"','rail-smoke',str(credentials),sys.executable,str(Path(__file__).resolve()),*sys.argv[1:]])
    if a.case=='live' and not os.environ.get('RAIL_HOSTED_API_KEY'):
        print('D5 skipped: no real model call; RAIL_HOSTED_API_KEY unavailable')
        return 2
    attempt=PACKET/'lanes/b-xchain/a2-impl'
    data=Path.home()/'t9/<user>/data/RAILWAY/b-xchain'
    (data/'raw').mkdir(parents=True,exist_ok=True)
    scratch=Path.home()/'.cache/agents/b-xchain'
    scratch.mkdir(parents=True,exist_ok=True)
    password=secrets.token_hex(24)
    secretfile=scratch/'docker-credentials.json'
    fd=os.open(secretfile,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as f: json.dump({'password':password},f)
    env=os.environ.copy()
    env.update(RAIL_SMOKE_PASSWORD=password,RAIL_SMOKE_ROOT=str(ROOT),RAIL_SMOKE_ATTEMPT=str(attempt),
        RAIL_SMOKE_DATA=str(data.resolve()),RAIL_CAPTURE_ROOT=str((Path.home()/'t9/<user>/data/RAILWAY/raw').resolve()),
        RAIL_SMOKE_LOADER=str(PACKET/'lanes/i-w4/a1/load_demo_data.py'),RAIL_SMOKE_MANIFEST=str(PACKET/'lanes/i-w2/a1/live-capture.json'),
        RAIL_T9_MARKER=str(marker.resolve()),RAIL_SMOKE_POSTGRES_PORT=str(a.postgres_port))
    for key,user in [('API','lane_api'),('EVIDENCE','lane_evidence'),('WORKSPACE','lane_workspace'),('MIGRATOR','postgres'),('DEMO_ACQ','acq_writer')]:
        env['RAIL_'+key+'_DATABASE_URL']=f'postgresql://{user}:{password}@db:5432/postgres'
    compose=['docker','compose','--env-file','/dev/null','-f',str(Path(__file__).with_name('compose.smoke.yaml')),'-p',a.project]
    def run(args):
        result=subprocess.run(compose+args,env=env,text=True,capture_output=True)
        output=(result.stdout+result.stderr).replace(password,'[redacted]')
        print(output,end='',flush=True)
        if result.returncode: raise RuntimeError('Docker smoke command failed: '+args[0])
    try:
        run(['up','-d','--wait','db'])
        run(['run','--rm','runner','python','tests/engine/RL/docker_case.py','setup'])
        run(['up','-d','--wait','evidence','workspace'])
        cases=['scripted','refusal','poison-cancel','scope-replay','live'] if a.case=='all' else [a.case]
        if a.case in ('scripted','all'):
            run(['run','--rm','runner','python','tests/engine/RL/docker_case.py','checks'])
        for case in cases:
            if case=='live' and not env.get('RAIL_HOSTED_API_KEY'):
                print('D5 skipped: no real model call; RAIL_HOSTED_API_KEY unavailable',flush=True)
                continue
            run(['run','--rm','runner','python','tests/engine/RL/docker_case.py',case])
    finally:
        try: run(['down','--volumes','--remove-orphans'])
        finally: secretfile.unlink(missing_ok=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
