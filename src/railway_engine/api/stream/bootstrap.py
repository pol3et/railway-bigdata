"""Minimal local answer stack, with retained-capture import and private local roles."""
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import secrets
import subprocess
import sys
from uuid import UUID, uuid5
from urllib.parse import urlsplit,urlunsplit
import psycopg
from psycopg import sql

SERVICES=('rail-evidence','rail-workspace','api','web')
PACKET=Path.home()/'work/railway-bigdata/.ship/orchestration/railway-design'


def local_environment(env,state=None):
    """The owner authorized this one local state file. Never print its contents."""
    state=state or Path.home()/'.local/state/railway-engine/dev-db.env'
    state.parent.mkdir(parents=True,exist_ok=True)
    if not state.exists():
        password=secrets.token_hex(24)
        fd=os.open(state,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'w') as f: f.write('RAIL_POSTGRES_PASSWORD='+password+'\n')
    if state.stat().st_mode & 0o077: raise ValueError('Local database state must have mode 600')
    stored=dict(line.split('=',1) for line in state.read_text().splitlines() if '=' in line)
    result={**stored,**env}
    password=result['RAIL_POSTGRES_PASSWORD']
    for key,user in [('MIGRATOR','rail_migrator'),('API','lane_api'),('AGENT','lane_agent'),('EVIDENCE','lane_evidence'),('WORKSPACE','lane_workspace'),('DEMO_ACQ','acq_writer')]:
        if not result.get('RAIL_'+key+'_DATABASE_URL'):
            result['RAIL_'+key+'_DATABASE_URL']=f'postgresql://{user}:{password}@database:5432/railway'
    return result


def host_url(url,port):
    parts=urlsplit(url)
    if parts.hostname!='database': return url
    return urlunsplit(parts._replace(netloc=parts.netloc.rsplit('@',1)[0]+f'@127.0.0.1:{port}'))


def provision(env):
    with psycopg.connect(env['RAIL_MIGRATOR_DATABASE_URL'],autocommit=True) as db:
        roles={'lane_api':['app_rw','rail_result_reader','rail_agent_writer'], 'lane_agent':['rail_agent_writer','rail_result_reader'],
          'lane_evidence':['rail_stats_reader','rail_catalog_reader','rail_record_reader','rail_result_reader','rail_result_writer','rail_step_runner'],
          'lane_workspace':['rail_widget_writer','rail_result_reader','rail_step_runner']}
        for name,members in roles.items():
            if not db.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(name,)).fetchone():
                db.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT PASSWORD {}').format(sql.Identifier(name),sql.Literal(env['RAIL_POSTGRES_PASSWORD'])))
            for member in members:
                db.execute(sql.SQL('GRANT {} TO {} WITH INHERIT TRUE').format(sql.Identifier(member),sql.Identifier(name)))
        db.execute(sql.SQL('ALTER ROLE acq_writer PASSWORD {}').format(sql.Literal(env['RAIL_POSTGRES_PASSWORD'])))
        if env['RAIL_DEMO_SCRIPTED_PROVIDER']=='1' and not db.execute("SELECT 1 FROM ops.rate_card WHERE model_id='scripted-test'").fetchone():
            db.execute("""INSERT INTO ops.rate_card(provider_profile,model_id,version,input_micro_usd_per_million,cached_micro_usd_per_million,
            cache_write_micro_usd_per_million,output_micro_usd_per_million,source_note,valid_from)
            VALUES('hosted','scripted-test','b-xweb-scripted',0,0,0,0,'SYNTHETIC test transport; no provider call',now())""")


def start(root):
    marker=Path(os.environ.get('RAIL_EXTERNAL_DRIVE_MARKER',str(Path.home()/'t9/README.md'))).expanduser()
    if not marker.is_file(): raise ValueError('external drive marker missing; mount the external drive before starting')
    hosted=Path.home()/'.config/railway/hosted.env'
    if hosted.is_file() and not os.environ.get('RAIL_HOSTED_LOADED'):
        os.environ['RAIL_HOSTED_LOADED']='1'
        os.execv('/bin/sh',['sh','-c','set -a; . "$1"; set +a; shift; exec "$@"','rail-dev',str(hosted),sys.executable,str(root/'infra/containers/platform_ops.py'),'dev'])
    env=local_environment(dict(os.environ))
    env.setdefault('COMPOSE_PROJECT_NAME','railway-engine')
    env.setdefault('RAIL_POSTGRES_PORT','55411');env.setdefault('RAIL_WEB_PORT','3000')
    env.setdefault('RAIL_RUNTIME','engine');env.setdefault('RAIL_PUBLIC_ORIGIN','http://localhost:'+env['RAIL_WEB_PORT'])
    env.setdefault('RAIL_RUNTIME_IMAGE','eng-int-runtime:local')
    env.setdefault('RAIL_RAW_ROOT',str(Path.home()/'t9/<user>/data/RAILWAY/raw'))
    raw=Path(env['RAIL_RAW_ROOT']).expanduser().resolve()
    if not raw.is_dir() or not raw.is_relative_to(marker.resolve().parent): raise ValueError('raw root must stay on the external drive')
    env['RAIL_RAW_ROOT']=str(raw)
    env.setdefault('RAIL_CAPTURE_MANIFEST',str(PACKET/'lanes/i-w2/a1/live-capture.json'))
    env.setdefault('RAIL_DEMO_LOADER',str(PACKET/'lanes/i-w4/a1/load_demo_data.py'))
    for key in ('RAIL_CAPTURE_MANIFEST','RAIL_DEMO_LOADER'):
        if not Path(env[key]).is_file(): raise ValueError(key+' is unavailable')
    env['RAIL_OUTPUT_ROOT']=str(Path(env.get('RAIL_OUTPUT_ROOT',root/'output')).resolve())
    output=Path(env['RAIL_OUTPUT_ROOT'])/'checkpoint/stream';output.mkdir(parents=True,exist_ok=True)
    env['RAIL_DEMO_RESULT']=str(output/'demo-data.json')
    scripted=not (env.get('RAIL_HOSTED_API_KEY') or env.get('RAIL_COURSE_API_KEY'))
    env['RAIL_DEMO_SCRIPTED_PROVIDER']='1' if scripted else '0'
    # This explicit test launcher replaces only the outbound provider transport.
    env['RAIL_STREAM_ENTRY']='tests/engine/ST/test_server.py' if scripted else '-m'
    env['RAIL_STREAM_MODULE']='serve' if scripted else 'railway_engine'
    from infra.containers.platform_ops import migration_files
    migration_files(root)
    command=['docker','compose','--env-file',os.devnull,'-p',env['COMPOSE_PROJECT_NAME'],'-f',str(root/'compose.yaml'),'-f',str(root/'src/railway_engine/api/stream/compose.scripted.yaml')]
    def run(args): subprocess.run(command+args,env=env,cwd=root,check=True)
    run(['up','-d','--no-deps','--wait','database'])
    run(['run','--rm','--no-deps','extension-probe'])
    run(['run','--rm','--no-deps','migrate'])
    local={k:host_url(v,env['RAIL_POSTGRES_PORT']) if k.endswith('_DATABASE_URL') else v for k,v in env.items()}
    provision(local)
    subprocess.run([sys.executable,env['RAIL_DEMO_LOADER']],env=local,cwd=root,check=True)
    loaded=json.loads(Path(env['RAIL_DEMO_RESULT']).read_text())
    from railway_engine.catalogue.reference import accept_reference
    with psycopg.connect(local['RAIL_MIGRATOR_DATABASE_URL'],autocommit=True) as db:
        accept_reference(db,actor_id=loaded['actor_id'],workspace_id=loaded['workspace_id'],
          request_id=str(uuid5(UUID(loaded['workspace_id']),'stream-demo-reference/1')),reason='Accept verified retained statistics for local comparison')
        env['RAIL_MODEL_SOURCE_ID']=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
    env.update(RAIL_DEMO_WORKSPACE_ID=loaded['workspace_id'],RAIL_DEMO_USER_ID=loaded['actor_id'])
    if scripted:
        qualification=dict(schema_version=1,profile='hosted',provider='scripted-test',model_id='scripted-test',model_revision=None,family='scripted-test',
          qualified_at=datetime.now(UTC).isoformat(),outcomes=dict(tool_calling=True,named_tool_choice=True,input_token_upper_bound=262144,concurrency=1),
          measurements=[],limitation='SYNTHETIC scripted transport only; no real model call')
        (output/'scripted-qualification.json').write_text(json.dumps(qualification)+'\n')
        env.update(RAIL_HOSTED_MODEL='scripted-test',RAIL_MODEL_QUALIFICATION='/rail/output/checkpoint/stream/scripted-qualification.json')
        print('No real model call: '+('engine runtime with the smoke provider boundary.' if env['RAIL_RUNTIME']=='engine' else 'scripted runtime.'),flush=True)
    run(['build','web'])
    run(['up','-d','--no-build','--no-deps','--force-recreate','--wait','--wait-timeout','120',*SERVICES])
    (output/'startup.json').write_text(json.dumps(dict(project=env['COMPOSE_PROJECT_NAME'],services=SERVICES,runtime=env['RAIL_RUNTIME'],scripted_provider=scripted,
      workspace_id=loaded['workspace_id'],user_id=loaded['actor_id'],counts=loaded['counts']))+'\n')
    print('Answer path healthy at '+env['RAIL_PUBLIC_ORIGIN'],flush=True)
