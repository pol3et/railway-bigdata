"""Own only b-xchain resources. Credentials stay in the process and a mode-600 file."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[3]
PACKET=Path('<home>/work/railway-bigdata/.ship/orchestration/railway-design')


def live_environment(environ):
    env=dict(environ)
    env.setdefault('RAIL_HOSTED_BASE_URL','https://api.openai.com/v1')
    env.setdefault('RAIL_HOSTED_MODEL','gpt-6-luna')
    env.setdefault('RAIL_HOSTED_REASONING_EFFORT','medium')
    return env


def remaining_cap(attempt):
    used=sum(int(json.loads(file.read_text())['charged_micro_usd']) for file in attempt.glob('live-budget-*.json'))
    remaining=min(500000,1000000-used)
    if remaining<=0:
        raise RuntimeError('Live attempt budget exhausted')
    return remaining


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--case',choices=['scripted','live','live-refusal','refusal','poison-cancel','scope-replay','all'],required=True)
    p.add_argument('--project',default='b-xchain')
    p.add_argument('--postgres-port',type=int,default=55456)
    a=p.parse_args()
    if a.project!='b-xchain' or a.postgres_port!=55456:
        p.error('This lane owns project b-xchain and port 55456 only')
    marker=Path.home()/'t9/README.md'
    if not marker.is_file(): raise RuntimeError('T9 marker missing')
    shared=subprocess.run(['docker','ps','--filter','label=com.docker.compose.project=rail-shared','--format','{{.Status}}'],capture_output=True,text=True,check=True).stdout
    if '(healthy)' not in shared: raise RuntimeError('Shared test server unavailable; never start or stop it here')
    credentials=Path(os.environ.get('RAIL_HOSTED_ENV_FILE','/dev/null'))
    live=a.case in ('live','live-refusal','all') and (bool(os.environ.get('RAIL_HOSTED_API_KEY')) or credentials!=Path('/dev/null') and credentials.is_file())
    if a.case in ('live','live-refusal') and not live:
        print('D5 skipped: no real model call; RAIL_HOSTED_API_KEY unavailable')
        return 2
    attempt=PACKET/'lanes/b-xchain/a3-live'
    data=Path.home()/'t9/<user>/data/RAILWAY/b-xchain-live'
    (data/'raw').mkdir(parents=True,exist_ok=True)
    scratch=Path.home()/'.cache/agents/b-xchain'
    scratch.mkdir(parents=True,exist_ok=True)
    password=secrets.token_hex(24)
    secretfile=scratch/'docker-credentials.json'
    fd=os.open(secretfile,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,'w') as f: json.dump({'password':password},f)
    env=live_environment(os.environ)
    env.update(RAIL_SMOKE_PASSWORD=password,RAIL_SMOKE_ROOT=str(ROOT),RAIL_SMOKE_ATTEMPT=str(attempt),
        RAIL_SMOKE_DATA=str(data.resolve()),RAIL_CAPTURE_ROOT=str((Path.home()/'t9/<user>/data/RAILWAY/raw').resolve()),
        RAIL_SMOKE_LOADER=str(PACKET/'lanes/i-w4/a1/load_demo_data.py'),RAIL_SMOKE_MANIFEST=str(PACKET/'lanes/i-w2/a1/live-capture.json'),
        RAIL_T9_MARKER=str(marker.resolve()),RAIL_SMOKE_POSTGRES_PORT=str(a.postgres_port))
    env['RAIL_SMOKE_HOSTED_FILE']=str(credentials.absolute())
    budget_file=None
    if live:
        cap=remaining_cap(attempt)
        budget_file=attempt/('live-budget-'+uuid4().hex+'.json')
        # Before any send, retain the whole allowance across a process crash.
        budget_file.write_text(json.dumps({'charged_micro_usd':cap,'unresolved':True})+'\n')
        env.update(RAIL_MODEL_BUDGET_SCOPE='b-xchain-live',RAIL_MODEL_SCOPE_CAP_MICRO_USD=str(cap),RAIL_LIVE_BUDGET_FILE='/evidence/'+budget_file.name)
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
            if case=='live' and not live:
                print('D5 skipped: no real model call; RAIL_HOSTED_API_KEY unavailable',flush=True)
                continue
            if case in ('live','live-refusal'):
                run(['run','--rm','runner','python','tests/engine/RL/docker_case.py','qualify'])
            run(['run','--rm','runner','python','tests/engine/RL/docker_case.py',case])
            if case=='live':
                run(['run','--rm','runner','python','tests/engine/RL/docker_case.py','live-refusal'])
    finally:
        try:
            if live:
                run(['run','--rm','runner','python','tests/engine/RL/docker_case.py','budget'])
        finally:
            try: run(['down','--volumes','--remove-orphans'])
            finally: secretfile.unlink(missing_ok=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())
