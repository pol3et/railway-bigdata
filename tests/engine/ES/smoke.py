"""Fixed project/ports; never manages the shared database server."""
import argparse
import json
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
ATTEMPT=Path(os.environ.get('RAIL_PACKET_DIR',ROOT/'.ship/orchestration/railway-design'))/'lanes/b-edit-scope/a3-dedup'
CASES={
 'normal':['tests/engine/ES/test_request.py','tests/engine/ES/test_turn.py','-k','full_task or exact_base or design_sentence'],
 'mismatch':['tests/engine/ES/test_scope.py','tests/engine/ES/test_turn.py','-k','substitution or early_final or append or status_scope or receipt'],
 'continuation':['tests/engine/ES/test_resume.py'],
 'permissions':['tests/engine/ES/test_permissions.py'],
 'interruption':['tests/engine/ES/test_turn.py','-k','interruption or failed_index or unsupported or second_effect'],
}

def main():
    p=argparse.ArgumentParser();p.add_argument('--case',choices=[*CASES,'system'],required=True)
    p.add_argument('--project',default='b-edit-scope');p.add_argument('--postgres-port',type=int,default=55480);p.add_argument('--web-port',type=int,default=3480)
    a=p.parse_args()
    if (a.project,a.postgres_port,a.web_port)!=('b-edit-scope',55480,3480):p.error('Only b-edit-scope on 55480/3480 is authorized')
    if not (Path.home()/'railway-data/README.md').is_file(): raise RuntimeError('T9 marker is required')
    data=Path.home()/'railway-data/b-edit-scope';data.mkdir(parents=True,exist_ok=True)
    evidence=ATTEMPT/'evidence';evidence.mkdir(parents=True,exist_ok=True)
    password=secrets.token_hex(24)
    env={k:v for k,v in os.environ.items() if not k.startswith('RAIL_')}
    env.update(RAIL_ES_PASSWORD=password,RAIL_ES_ROOT=str(ROOT),RAIL_ES_DATA=str(data.resolve()),RAIL_ES_EVIDENCE=str(evidence),
        RAIL_ES_COMMIT=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip())
    for label,user in [('MIGRATOR','postgres'),('API','lane_api'),('AGENT','lane_agent'),('EVIDENCE','lane_evidence'),('WORKSPACE','lane_workspace')]:
        env['RAIL_'+label+'_DATABASE_URL']=f'postgresql://{user}:{password}@database:5432/postgres'
    compose=['docker','compose','--env-file','/dev/null','-f',str(Path(__file__).with_name('compose.yaml')),'-p','b-edit-scope']
    logs=[]
    def run(command,required=True):
        result=subprocess.run(compose+command,env=env,text=True,capture_output=True)
        output=(result.stdout+result.stderr).replace(password,'[redacted]')
        logs.append(output);print(output,end='',flush=True)
        if required and result.returncode: raise RuntimeError('Docker command failed: '+command[0])
        return result.returncode
    try:
        if not (data/'test-deps/sqlparse').is_dir():
            run(['run','--rm','runner','uv','pip','install','--target','/lane/test-deps','pytest==9.0.1','sqlparse==0.6.0'])
        if a.case=='system':
            # Only the system case starts services; shared-DB cases run a disposable runner.
            for path in ('public','synthetic'):
                # Storage byte registry is recreated with the owned database, so
                # existing immutable bytes may be reused by the fixture publisher.
                shutil.rmtree(data/path,ignore_errors=True)
                (data/path).mkdir(exist_ok=True)
            (evidence/'events.ndjson').write_text('')
            (evidence/'invalid-terminal.ndjson').write_text('')
            for name in ('checks.json','versions.json','requests.json'):
                (evidence/name).unlink(missing_ok=True)
            run(['up','-d','--wait','database'])
            run(['run','--rm','runner','python','-m','tests.engine.ES.system','setup'])
            run(['up','-d','--wait','rail-evidence','rail-workspace','api','web'])
            run(['run','--rm','runner','python','-m','tests.engine.ES.system','before-restart'])
            run(['restart','api'])
            run(['up','-d','--wait','api'])
            run(['run','--rm','runner','python','-m','tests.engine.ES.system','after-restart'])
        else:
            run(['run','--rm','runner','python','-m','pytest',*CASES[a.case],'-q','-p','no:cacheprovider','--basetemp=/lane/pytest'])
    finally:
        run(['logs','--no-color','--tail','2000','api','web','rail-evidence','rail-workspace'],False)
        run(['down','--volumes','--remove-orphans'],False)
        inventory={kind:subprocess.check_output(['docker',kind,'ls','-q','--filter','label=com.docker.compose.project=b-edit-scope'],text=True).split() for kind in ('container','network','volume')}
        cleanup=dict(case=a.case,resources=inventory,clean=not any(inventory.values()))
        (evidence/(a.case+'-cleanup.json')).write_text(json.dumps(cleanup,indent=2)+'\n')
        (evidence/'cleanup.json').write_text(json.dumps(cleanup,indent=2)+'\n')
        (evidence/(a.case+'.txt')).write_text(''.join(logs))
        assert cleanup['clean'],cleanup

if __name__=='__main__':main()
