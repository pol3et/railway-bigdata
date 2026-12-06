"""Owned full-stack smoke, retained captures, scripted provider, automatic cleanup."""
import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
OUT=Path(os.environ.get('RAIL_PACKET_DIR',ROOT/'.ship/orchestration/railway-design'))/'lanes/b-lookup/a2-impl'
sys.path.insert(0,str(ROOT));sys.path.insert(0,str(ROOT/'src'))


def main():
    p=argparse.ArgumentParser()
    p.add_argument('--case',required=True,choices=['normal','edges','system'])
    p.add_argument('--project',required=True,choices=['b-lookup'])
    p.add_argument('--postgres-port',type=int,required=True,choices=[55482])
    p.add_argument('--web-port',type=int,required=True,choices=[3482])
    a=p.parse_args()
    marker=Path.home()/'railway-data/README.md'
    if not marker.is_file():raise RuntimeError('T9 marker absent; no local fallback')
    data=Path.home()/'railway-data/b-lookup';raw=data/'raw';raw.mkdir(parents=True,exist_ok=True)
    from railway_engine.bootstrap.retained import default_manifest
    from railway_engine.storage import Storage
    manifest=default_manifest()
    for item in manifest['captures']:
        key=Storage.key(item['sha256']);target=raw/key;target.parent.mkdir(parents=True,exist_ok=True)
        original=Path.home()/'railway-data/raw'/key
        if not target.exists():os.link(original,target)
        if not os.path.samefile(original,target):raise RuntimeError('Retained inputs must share their original inode')
    from railway_engine.api.stream.bootstrap import model_environment, provision, host_url
    password=secrets.token_hex(24)
    env=model_environment(dict(os.environ,RAIL_MODEL_PROFILE='scripted'),ROOT)
    env.update(COMPOSE_PROJECT_NAME='b-lookup',RAIL_LANE='b-lookup',RAIL_POSTGRES_PORT='55482',RAIL_WEB_PORT='3482',
        RAIL_RUNTIME_IMAGE='eng-int-runtime:local',RAIL_WEB_IMAGE='railway-engine-web:local',
        RAIL_POSTGRES_PASSWORD=password,RAIL_RAW_ROOT=str(raw),RAIL_EXTERNAL_DRIVE_MARKER=str(marker.resolve()),
        RAIL_OUTPUT_ROOT=str(OUT),RAIL_DEMO_RESULT=str(OUT/'loaded-data.json'),RAIL_RUNTIME='engine',
        RAIL_PUBLIC_ORIGIN='http://localhost:3482',RAIL_LOOKUP_CASE=a.case)
    # No credential file is opened. Private disposable passwords stay in memory.
    for label,user in [('MIGRATOR','rail_migrator'),('API','lane_api'),('AGENT','lane_agent'),('EVIDENCE','lane_evidence'),('WORKSPACE','lane_workspace'),('DEMO_ACQ','acq_writer')]:
        env['RAIL_'+label+'_DATABASE_URL']=f'postgresql://{user}:{password}@database:5432/railway'
    compose=['docker','compose','--env-file',os.devnull,'-p','b-lookup','--profile','system','-f',str(ROOT/'compose.yaml'),'-f',str(Path(__file__).with_name('compose.smoke.yaml'))]
    def run(command):
        done=subprocess.run(compose+command,cwd=ROOT,env=env,text=True,capture_output=True)
        output=(done.stdout+done.stderr).replace(password,'[redacted]')
        with (OUT/(a.case+'-docker.txt')).open('a') as f:f.write(' '.join(command)+'\n'+output)
        print(' '.join(command)+f': exit {done.returncode}',flush=True)
        if done.returncode:raise RuntimeError(output[-3000:])
    OUT.mkdir(parents=True,exist_ok=True)
    try:
        run(['up','-d','--no-deps','--no-build','--wait','database'])
        run(['run','--rm','--no-deps','extension-probe'])
        run(['run','--rm','--no-deps','migrate'])
        local={k:host_url(v,'55482') if k.endswith('_DATABASE_URL') else v for k,v in env.items()}
        provision(local)
        done=subprocess.run([sys.executable,'-m','railway_engine','bootstrap','load'],cwd=ROOT,env=local,text=True,capture_output=True)
        (OUT/(a.case+'-load.txt')).write_text((done.stdout+done.stderr).replace(password,'[redacted]'))
        if done.returncode:raise RuntimeError('Tracked retained loader failed; see load evidence')
        loaded=json.loads((OUT/'loaded-data.json').read_text())
        import psycopg
        with psycopg.connect(local['RAIL_MIGRATOR_DATABASE_URL'],autocommit=True) as db:
            env['RAIL_MODEL_SOURCE_ID']=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
        env.update(RAIL_DEMO_WORKSPACE_ID=loaded['workspace_id'],RAIL_DEMO_USER_ID=loaded['actor_id'])
        from railway_engine.models.composition import scripted_profile,profile_identity,identity_sha256
        profile=scripted_profile();qualification=dict(schema_version=2,**profile_identity(profile),identity_sha256=identity_sha256(profile),
            qualified_at=datetime.now(UTC).isoformat(),outcomes=dict(tool_calling=True,named_tool_choice=True,forced_final=True,forced_route=True,usage_fields=True,input_token_upper_bound=262144,concurrency=1),measurements=[],limitation='Scripted provider; no live-model quality or checkpoint claim')
        q=OUT/'checkpoint/stream/scripted-qualification.json';q.parent.mkdir(parents=True,exist_ok=True);q.write_text(json.dumps(qualification)+'\n')
        run(['up','-d','--no-build','--no-deps','--wait','--wait-timeout','120','rail-evidence','rail-workspace','api','web'])
        from tests.engine.LU.system import scenario
        import asyncio
        checks=asyncio.run(scenario(a.case,env,local,run))
        checks.update(commit=subprocess.check_output(['git','rev-parse','HEAD'],text=True).strip(),provider='scripted provider',source_hashes={i['item_key']:i['sha256'] for i in manifest['captures']})
        (OUT/(a.case+'-checks.json')).write_text(json.dumps(checks,indent=2)+'\n')
        (OUT/'checks.json').write_text(json.dumps(checks,indent=2)+'\n')
        print(json.dumps(checks),flush=True)
    except Exception:
        logs=subprocess.run(compose+['logs','--no-color','api'],cwd=ROOT,env=env,text=True,capture_output=True)
        (OUT/(a.case+'-api-log.txt')).write_text((logs.stdout+logs.stderr).replace(password,'[redacted]'))
        raise
    finally:
        run(['down','--volumes','--remove-orphans'])
        inventory={kind:subprocess.check_output(['docker',kind,'ls','-q','--filter','label=com.docker.compose.project=b-lookup'],text=True).split() for kind in ('container','network','volume')}
        cleanup=dict(project='b-lookup',resources=inventory,clean=not any(inventory.values()))
        (OUT/'cleanup.json').write_text(json.dumps(cleanup,indent=2)+'\n')
        assert cleanup['clean']


if __name__=='__main__':main()
