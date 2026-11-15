"""Run only b-task services; clean only b-task resources even after failures."""
import argparse
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
PACKET = Path('<home>/work/railway-bigdata/.ship/orchestration/railway-design')
ATTEMPT = PACKET / 'lanes/b-task/a2-impl'


def live_gateway_limits(limits):
    """Supply this lane's authorized cap through G's existing host interface.

    The generic environment helper gives unknown scope names a $0.02 run cap,
    below the qualified worst-case input reservation. Only this test runner
    supplies the explicitly authorized $0.10 (or remaining smaller) run cap.
    SQL still enforces both cumulative scope and per-run limits.
    """
    if limits.get('budget_scope') != 'b-task-live' or not 1 <= limits.get('scope_cap_micro_usd', 0) <= 100000:
        raise ValueError('Live runner requires the authorized b-task-live budget')
    return limits | dict(run_cap_micro_usd=limits['scope_cap_micro_usd'])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--case', choices=['exact','scope-attack','partial-replay','live'], required=True)
    parser.add_argument('--project', required=True)
    parser.add_argument('--postgres-port', type=int, required=True)
    args = parser.parse_args()
    if args.project != 'b-task' or args.postgres_port != 55468:
        parser.error('Only project b-task and PostgreSQL port 55468 are authorized')
    marker = Path.home() / 't9/README.md'
    if not marker.is_file(): raise RuntimeError('T9 marker is unavailable')
    data = Path.home() / 't9/<user>/data/RAILWAY/b-task'
    raw = data / 'raw'; raw.mkdir(parents=True, exist_ok=True)
    captures = Path.home() / 't9/<user>/data/RAILWAY/raw'
    manifest = PACKET / 'lanes/i-w2/a1/live-capture.json'
    # Retained public bytes share an inode, never a second raw copy.
    for capture in json.loads(manifest.read_text())['captures']:
        sha = capture['sha256']
        # Storage's canonical key is read from local code, without importing dependencies.
        from railway_engine.storage import Storage
        key = Path(Storage.key(sha))
        target = raw / key; target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists(): os.link(captures / key, target)
        if not os.path.samefile(captures / key, target):
            raise RuntimeError('Lane raw input must be a hard link to the retained capture')
    qualification = PACKET / 'lanes/b-xweb/a3-fix/startup-hosted.json'
    record = json.loads(qualification.read_text())
    if record.get('model_id') != 'gpt-6-luna' or record.get('reasoning_effort') != 'low':
        raise RuntimeError('A matching live luna-low qualification is required')
    password = secrets.token_hex(24)
    env = dict(os.environ)
    # Hosted credentials are only ever mounted by pathname. This runner never opens them.
    env.pop('RAIL_HOSTED_API_KEY', None)
    env.update(RAIL_SMOKE_PASSWORD=password, RAIL_SMOKE_ROOT=str(ROOT), RAIL_SMOKE_ATTEMPT=str(ATTEMPT),
        RAIL_SMOKE_DATA=str(data.resolve()), RAIL_CAPTURE_ROOT=str(captures.resolve()),
        RAIL_SMOKE_LOADER=str(PACKET/'lanes/i-w4/a1/load_demo_data.py'), RAIL_SMOKE_MANIFEST=str(manifest),
        RAIL_T9_MARKER=str(marker.resolve()), RAIL_SMOKE_POSTGRES_PORT='55468',
        RAIL_SMOKE_QUALIFICATION=str(qualification), RAIL_HOSTED_MODEL='gpt-6-luna',
        RAIL_HOSTED_REASONING_EFFORT='low', RAIL_HOSTED_BASE_URL='https://api.openai.com/v1',
        RAIL_SMOKE_HOSTED_FILE='<home>/orca/workspaces/railway-bigdata/main/local.env' if args.case=='live' else '/dev/null',
        RAIL_MODEL_BUDGET_SCOPE='b-task-live', RAIL_MODEL_SCOPE_CAP_MICRO_USD='100000',
        RAIL_SMOKE_COMMIT=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip())
    for label,user in [('API','lane_api'),('EVIDENCE','lane_evidence'),('WORKSPACE','lane_workspace'),('MIGRATOR','postgres'),('DEMO_ACQ','acq_writer')]:
        env['RAIL_'+label+'_DATABASE_URL']=f'postgresql://{user}:{password}@db:5432/postgres'
    if args.case=='live':
        previous = [json.loads(p.read_text()) for p in ATTEMPT.glob('live-budget-*.json')]
        if any(p['unresolved'] for p in previous): raise RuntimeError('Previous live reservation is unresolved; no paid retry')
        remaining=100000-sum(int(p['charged_micro_usd']) for p in previous)
        if remaining<=0: raise RuntimeError('The $0.10 lane live budget is exhausted')
        budget_file=ATTEMPT/('live-budget-'+uuid4().hex+'.json')
        budget_file.write_text(json.dumps({'charged_micro_usd':remaining,'unresolved':True})+'\n')
        env.update(RAIL_MODEL_SCOPE_CAP_MICRO_USD=str(remaining),RAIL_LIVE_BUDGET_FILE='/evidence/'+budget_file.name)
    compose=['docker','compose','--env-file','/dev/null','-f',str(Path(__file__).with_name('compose.smoke.yaml')),'-p','b-task']
    log=[]
    def run(command):
        result=subprocess.run(compose+command,env=env,text=True,capture_output=True)
        output=(result.stdout+result.stderr).replace(password,'[redacted]')
        log.append(output)
        print(output,end='',flush=True)
        if result.returncode: raise RuntimeError('Docker operation failed: '+command[0])
    ready=False
    try:
        run(['up','-d','--wait','db'])
        run(['run','--rm','runner','python','tests/engine/BT/docker_case.py','setup'])
        ready=True
        run(['up','-d','--wait','evidence','workspace'])
        run(['run','--rm','runner','python','tests/engine/BT/docker_case.py',args.case])
    finally:
        try:
            if ready and args.case=='live': run(['run','--rm','runner','python','tests/engine/BT/docker_case.py','budget'])
        finally:
            try: run(['down','--volumes','--remove-orphans'])
            finally:
                inventory={kind:subprocess.check_output(['docker',kind,'ls','-q','--filter','label=com.docker.compose.project=b-task'],text=True).split()
                           for kind in ('container','network','volume')}
                cleanup=dict(case=args.case,project='b-task',resources=inventory,clean=not any(inventory.values()))
                (ATTEMPT/'cleanup.json').write_text(json.dumps(cleanup,indent=2)+'\n')
                (ATTEMPT/f'{args.case}-cleanup.json').write_text(json.dumps(cleanup,indent=2)+'\n')
                (ATTEMPT/f'{args.case}-test-results.txt').write_text(''.join(log))
                with (ATTEMPT/'test-results.txt').open('a') as stream: stream.write(f'\nCASE {args.case}\n'+''.join(log))
    return 0


if __name__=='__main__':
    sys.path.insert(0,str(ROOT/'src'))
    raise SystemExit(main())
