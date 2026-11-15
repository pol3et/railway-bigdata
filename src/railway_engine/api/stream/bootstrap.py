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


def model_environment(env,root):
    """Public configuration only; the shared loader reads credentials in-container."""
    env=dict(env)
    for line in (root/'infra/config/hosted.dev.env.example').read_text().splitlines():
        if line and not line.startswith('#'):
            key,value=line.split('=',1)
            env.setdefault(key,value)
    live=env.get('RAIL_RUNTIME','engine')!='scripted' and bool(env.get('RAIL_HOSTED_ENV_FILE') or env.get('RAIL_HOSTED_API_KEY'))
    env.update(RAIL_DEMO_SCRIPTED_PROVIDER='0' if live else '1',
        RAIL_STREAM_ENTRY='-m' if live else 'tests/engine/ST/test_server.py',
        RAIL_STREAM_MODULE='railway_engine' if live else 'serve',
        RAIL_CONTAINER_HOSTED_ENV_FILE='/run/railway/hosted.env' if env.get('RAIL_HOSTED_ENV_FILE') and live else '',
        RAIL_MODEL_BUDGET_SCOPE='b-xweb-live' if live else 'b-xweb',
        RAIL_MODEL_SCOPE_CAP_MICRO_USD='300000',
        RAIL_MODEL_NOTICE='' if live else 'Scripted model · no real model call')
    if live:
        env.setdefault('RAIL_MODEL_QUALIFICATION','/rail/output/checkpoint/stream/qualification/hosted.json')
    else:
        env.update(RAIL_HOSTED_MODEL='scripted-test',RAIL_HOSTED_REASONING_EFFORT='',
            RAIL_MODEL_QUALIFICATION='/rail/output/checkpoint/stream/scripted-qualification.json')
    return env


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
          'lane_evidence':['rail_stats_reader','rail_catalog_reader','rail_record_reader','rail_document_reader','rail_result_reader','rail_result_writer','rail_step_runner'],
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
        if env['RAIL_DEMO_SCRIPTED_PROVIDER']=='0':
            from railway_engine.models.settings import rate_card_from_config
            rate=rate_card_from_config()
            if rate['model_id']!=env['RAIL_HOSTED_MODEL']: raise ValueError('No reviewed rate card for configured model')
            if not db.execute('SELECT 1 FROM ops.rate_card WHERE model_id=%s AND version=%s',(rate['model_id'],rate['version'])).fetchone():
                keys=list(rate)
                db.execute(sql.SQL('INSERT INTO ops.rate_card({}) VALUES({})').format(
                    sql.SQL(',').join(map(sql.Identifier,keys)),sql.SQL(',').join(sql.Placeholder() for _ in keys)),list(rate.values()))


def qualification_available(env, path):
    """Verify public saved qualification against its original database and scope."""
    if not path.is_file(): return False
    record=json.loads(path.read_text())
    attempts=[m.get('attempt_id') for m in record.get('measurements',[])]
    if not (record.get('model_id')==env['RAIL_HOSTED_MODEL']
        and record.get('reasoning_effort')==env.get('RAIL_HOSTED_REASONING_EFFORT')
        and all(record.get('outcomes',{}).get(k) is True for k in ('named_tool_choice','forced_final','forced_route','usage_fields'))
        and len(attempts)==4 and all(attempts)): return False
    with psycopg.connect(env['RAIL_MIGRATOR_DATABASE_URL']) as db:
        known=db.execute("""SELECT count(*) FROM ops.admin_action a JOIN ops.model_call c ON c.id=a.request_id
            WHERE a.request_id=ANY(%s::uuid[]) AND a.params->>'budget_scope'='b-xweb-live' AND c.usage_known""",(attempts,)).fetchone()[0]
    return known==4


def qualify_model():
    """Every capability probe uses the shared gateway and current scope cap."""
    from uuid import uuid4
    from railway_engine.db.serving import ServingStore
    from railway_engine.runtime.loop.host import admit
    from railway_engine.models.cli import main as qualify
    path=Path(os.environ['RAIL_MODEL_QUALIFICATION'])
    with psycopg.connect(os.environ['RAIL_API_DATABASE_URL'],autocommit=True) as db:
        c=dict(workspace_id=os.environ['RAIL_DEMO_WORKSPACE_ID'],user_id=os.environ['RAIL_DEMO_USER_ID'],
            conversation_id=None,agent_run_id=None,task_id=None,turn_id=None,tool_call_id=None,idempotency_key=str(uuid4()),
            origin='chat',base_version=None,task=None,source_asof=None,system_asof=None)
        c['conversation_id']=str(ServingStore(db).create_conversation(c,'Hosted browser qualification'))
        c,_,_=admit(db,c,'Qualify bounded hosted browser calls',str(uuid4()))
        ok=False
        try:
            result=qualify(['qualify','--live','--profiles','hosted','--checks','named_tool_choice,forced_final,forced_route,usage_fields',
                '--workspace-id',c['workspace_id'],'--agent-run-id',c['agent_run_id'],'--out',str(path.parent)])
            ok=result==0
        finally:
            ServingStore(db).finish_run(c,c['agent_run_id'],dict(status='completed' if ok else 'failed',terminal_reason='model_qualification'))
        if not ok: raise ValueError('Hosted qualification failed; inspect sanitized qualification and ledger')
        print('Hosted qualification passed through the shared gateway',flush=True)


def start(root):
    marker=Path(os.environ.get('RAIL_EXTERNAL_DRIVE_MARKER',str(Path.home()/'t9/README.md'))).expanduser()
    if not marker.is_file(): raise ValueError('external drive marker missing; mount the external drive before starting')
    env=model_environment(local_environment(dict(os.environ)),root)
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
    scripted=env['RAIL_DEMO_SCRIPTED_PROVIDER']=='1'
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
    else:
        qualification=Path(env['RAIL_MODEL_QUALIFICATION'])
        if qualification.is_relative_to('/rail/output'):
            qualification=Path(env['RAIL_OUTPUT_ROOT'])/qualification.relative_to('/rail/output')
        if qualification_available(local,qualification):
            print('Reusing ledgered hosted qualification; no additional calls',flush=True)
        else:
            run(['run','--rm','--no-deps','api','python','-m','railway_engine.api.stream.bootstrap','qualify'])
    run(['build','web'])
    run(['up','-d','--no-build','--no-deps','--force-recreate','--wait','--wait-timeout','120',*SERVICES])
    (output/'startup.json').write_text(json.dumps(dict(project=env['COMPOSE_PROJECT_NAME'],services=SERVICES,runtime=env['RAIL_RUNTIME'],scripted_provider=scripted,
      workspace_id=loaded['workspace_id'],user_id=loaded['actor_id'],counts=loaded['counts']))+'\n')
    print('Answer path healthy at '+env['RAIL_PUBLIC_ORIGIN'],flush=True)


if __name__=='__main__':
    if sys.argv[1:]!=['qualify']: raise SystemExit('Only qualify is available')
    qualify_model()
