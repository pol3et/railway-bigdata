"""Model-free Docker checks. Never manages the shared database lifecycle."""
import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[3]
PACKET=Path.home()/'work/railway-bigdata/.ship/orchestration/railway-design'
ATTEMPT=PACKET/'lanes/b-run-residual/a2-impl'
DATA=Path.home()/'t9/<user>/data/RAILWAY/b-run-residual'


def run(command,env,**kwargs):
    return subprocess.run(command,env=env,cwd=ROOT,check=True,**kwargs)


class Stack:
    def __init__(self,project='b-run-residual',port=55478):
        if project!='b-run-residual' or port!=55478:
            raise ValueError('Only the assigned project b-run-residual and port 55478 are allowed')
        if not (Path.home()/'t9/README.md').is_file():
            raise RuntimeError('T9 marker missing')
        DATA.mkdir(parents=True,exist_ok=True)
        self.env=dict(os.environ)
        # Ephemeral test credentials are generated in memory, never read or logged.
        password=secrets.token_hex(20)
        self.env.update(COMPOSE_PROJECT_NAME=project,RAIL_POSTGRES_PORT=str(port),RAIL_WEB_PORT='3478',
            RAIL_POSTGRES_PASSWORD=password,RAIL_RUNTIME_IMAGE='eng-int-runtime:local',RAIL_RUNTIME='engine',
            RAIL_RAW_ROOT=str(Path.home()/'t9/<user>/data/RAILWAY/raw'),RAIL_OUTPUT_ROOT=str(DATA/'output'),
            RAIL_BR_DATA=str(DATA),RAIL_MODEL_PROFILE='scripted',RAIL_EXTERNAL_DRIVE_MARKER=str(Path.home()/'t9/README.md'),RAIL_DEMO_SCRIPTED_PROVIDER='1',RAIL_HOSTED_ENV_FILE='/dev/null',
            RAIL_CONTAINER_HOSTED_ENV_FILE='',RAIL_HOSTED_API_KEY='',RAIL_COURSE_API_KEY='',
            RAIL_COURSE_ENV_FILE='/dev/null',RAIL_CONTAINER_COURSE_ENV_FILE='',RAIL_MODEL_RATE_CARD='/dev/null',
            RAIL_HOSTED_MODEL='scripted-test',RAIL_HOSTED_REASONING_EFFORT='',RAIL_STREAM_ENTRY='tests/engine/ST/test_server.py',
            RAIL_STREAM_MODULE='serve',RAIL_PUBLIC_ORIGIN='http://localhost:3478',
            RAIL_MODEL_QUALIFICATION='/rail/output/checkpoint/stream/scripted-qualification.json',
            RAIL_CAPTURE_MANIFEST=str(PACKET/'lanes/i-w2/a1/live-capture.json'),
            RAIL_TEST_DATABASE_URL='postgresql://postgres@host.docker.internal:55430/postgres')
        for label,role in [('MIGRATOR','rail_migrator'),('API','lane_api'),('AGENT','lane_agent'),('EVIDENCE','lane_evidence'),('WORKSPACE','lane_workspace'),('DEMO_ACQ','acq_writer'),('ADMIN_RO','br_admin_ro'),('ADMIN_OPS','br_admin_ops')]:
            self.env['RAIL_'+label+'_DATABASE_URL']=f'postgresql://{role}:{password}@database:5432/railway'
        self.command=['docker','compose','--env-file',os.devnull,'-p',project,'--profile','system','--profile','br','-f',str(ROOT/'compose.yaml'),
                      '-f',str(ROOT/'src/railway_engine/api/stream/compose.scripted.yaml'),'-f',str(ROOT/'tests/engine/BR/compose.yaml')]
        (DATA/'output/checkpoint/stream').mkdir(parents=True,exist_ok=True)

    def compose(self,*args,**kwargs):
        return run(self.command+list(args),self.env,**kwargs)

    def start(self):
        from railway_engine.api.stream.bootstrap import provision,host_url
        import psycopg
        from psycopg import sql
        from railway_engine.catalogue.reference import accept_reference
        self.compose('up','-d','--no-deps','--wait','database')
        self.compose('run','--rm','--no-deps','extension-probe')
        self.compose('run','--rm','--no-deps','migrate')
        local={k:host_url(v,self.env['RAIL_POSTGRES_PORT']) if k.endswith('_DATABASE_URL') else v for k,v in self.env.items()}
        provision(local)
        for name,role in [('br_admin_ro','admin_ro'),('br_admin_ops','admin_ops')]:
            with psycopg.connect(local['RAIL_MIGRATOR_DATABASE_URL'],autocommit=True) as db:
                db.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT PASSWORD {}').format(sql.Identifier(name),sql.Literal(self.env['RAIL_POSTGRES_PASSWORD'])))
                db.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier(role),sql.Identifier(name)))
        result=DATA/'output/demo-data.json'
        local['RAIL_DEMO_RESULT']=str(result)
        run([sys.executable,str(PACKET/'lanes/i-w4/a1/load_demo_data.py')],local)
        loaded=json.loads(result.read_text())
        with psycopg.connect(local['RAIL_MIGRATOR_DATABASE_URL'],autocommit=True) as db:
            accept_reference(db,actor_id=loaded['actor_id'],workspace_id=loaded['workspace_id'],request_id=str(uuid4()),reason='BR retained-source Docker acceptance')
            self.env['RAIL_MODEL_SOURCE_ID']=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
            legacy=db.execute('SELECT count(*) FROM conv.agent_run a WHERE status=\'running\' AND NOT EXISTS(SELECT FROM conv.run_control r WHERE r.run_id=a.id)').fetchone()[0]
        self.env.update(RAIL_DEMO_WORKSPACE_ID=loaded['workspace_id'],RAIL_DEMO_USER_ID=loaded['actor_id'])
        from railway_engine.models.composition import scripted_profile,profile_identity,identity_sha256
        profile=scripted_profile()
        record=dict(schema_version=2,**profile_identity(profile),identity_sha256=identity_sha256(profile),
            qualified_at=datetime.now(UTC).isoformat(),outcomes=dict(tool_calling=True,named_tool_choice=True,
            forced_final=True,forced_route=True,usage_fields=True,input_token_upper_bound=262144,concurrency=1),
            measurements=[],limitation='Synthetic provider wire; no hosted call')
        (DATA/'output/checkpoint/stream/scripted-qualification.json').write_text(json.dumps(record))
        self.compose('up','-d','--no-build','--no-deps','--wait','--wait-timeout','120','rail-evidence','rail-workspace','api')
        print(json.dumps(dict(legacy_unleased_running=legacy,loaded=loaded['counts'])),flush=True)

    def inside(self,case):
        self.compose('run','--rm','--no-deps','br-runner','python','tests/engine/BR/system.py','--inside',case)

    def close(self):
        self.compose('down','--volumes','--remove-orphans')


def shared(port,suites):
    stack=Stack()
    stack.env['RAIL_TEST_DATABASE_URL']=f'postgresql://postgres@host.docker.internal:{port}/postgres'
    try:
        # Exact test extra from pyproject; runtime dependencies remain in the reused image.
        stack.compose('run','--rm','--no-deps','br-runner','uv','pip','install','--target','/rail/data/test-deps','pytest==9.0.1')
        paths=[str(Path(base)/suite) for suite in suites.split(',') for base in ('tests/engine','db/tests') if (ROOT/base/suite).is_dir()]
        stack.compose('run','--rm','--no-deps','br-runner','env','-u','RAIL_MODEL_PROFILE','-u','RAIL_WORKSPACE_DATABASE_URL','-u','RAIL_EVIDENCE_DATABASE_URL','-u','RAIL_API_DATABASE_URL',
                      'python','-m','pytest',*paths,'-q','--tb=short','-k','not test_compose_keeps_owner_file_read_only_and_avoids_empty_key_shadow','-o','cache_dir=/tmp/pytest-cache','-o','faulthandler_timeout=20',timeout=600)
    finally:
        stack.close()


def main():
    parser=argparse.ArgumentParser();sub=parser.add_subparsers(dest='mode',required=True)
    sh=sub.add_parser('shared');sh.add_argument('--shared-port',type=int,default=55430);sh.add_argument('--suites',default='BR,G,RL,ST')
    st=sub.add_parser('stack');st.add_argument('--project',default='b-run-residual');st.add_argument('--port',type=int,default=55478)
    st.add_argument('--case',choices=['normal-replay','kill-restart','blocked-finalization','permissions-races'],required=True)
    args=parser.parse_args()
    if args.mode=='shared':
        shared(args.shared_port,args.suites);return
    stack=Stack(args.project,args.port)
    try:
        stack.start()
        if args.case=='kill-restart':
            stack.inside('kill-online')
            stack.compose('stop','api')
            stack.inside('kill-offline')
        else:
            stack.inside(args.case)
    finally:
        stack.close()


if __name__=='__main__':main()
