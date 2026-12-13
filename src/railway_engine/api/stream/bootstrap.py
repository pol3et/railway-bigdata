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
from railway_engine.data_root import data_root, default_marker
from psycopg import sql

SERVICES=('rail-evidence','rail-workspace','rail-web','worker-net-express','worker-doc-express','reaper','api','web')
from railway_engine.models.composition import selected_profile_name, CRITICAL


def model_environment(env,root):
    """Public paths/settings only; selected credentials are read in the container."""
    env=dict(env)
    search_file=env.get('RAIL_TAVILY_ENV_FILE')
    if search_file and any(env.get(key) and Path(search_file).resolve()==Path(env[key]).resolve()
            for key in ('RAIL_HOSTED_ENV_FILE','RAIL_COURSE_ENV_FILE')):
        raise ValueError('Web search requires a dedicated credential file mounted only in rail-web')
    name=selected_profile_name(env)
    env['RAIL_MODEL_PROFILE']=name
    for line in (root/'infra/config/hosted.dev.env.example').read_text().splitlines():
        if line and not line.startswith('#'):
            key,value=line.split('=',1)
            env.setdefault(key,value)
    live=name!='scripted'
    for other in ('hosted','course'):
        if name!=other:
            env['RAIL_'+other.upper()+'_ENV_FILE']=''
            env.pop('RAIL_'+other.upper()+'_API_KEY',None)
    env.update(RAIL_DEMO_SCRIPTED_PROVIDER='0' if live else '1',
        RAIL_STREAM_ENTRY='-m' if live else 'tests/engine/ST/test_server.py',
        RAIL_STREAM_MODULE='railway_engine' if live else 'serve',
        RAIL_CONTAINER_HOSTED_ENV_FILE='/run/railway/hosted.env' if name=='hosted' and env.get('RAIL_HOSTED_ENV_FILE') else '',
        RAIL_CONTAINER_COURSE_ENV_FILE='/run/railway/course.env' if name=='course' and env.get('RAIL_COURSE_ENV_FILE') else '',
        RAIL_MODEL_NOTICE='' if live else 'Scripted model · no real model call')
    if live:
        from railway_engine.models.settings import rate_card_path, rate_card_from_config, ModelUnavailable
        path=rate_card_path(name,env).resolve()
        if rate_card_from_config(path)['provider_profile']!=name:
            raise ModelUnavailable('No matching reviewed model rate card')
        env['RAIL_MODEL_RATE_CARD']=str(path)
        env.setdefault('RAIL_MODEL_QUALIFICATION',f'/rail/output/checkpoint/stream/qualification/{name}.json')
    else:
        env.update(RAIL_HOSTED_MODEL='scripted-test',RAIL_HOSTED_REASONING_EFFORT='',
            RAIL_MODEL_QUALIFICATION='/rail/output/checkpoint/stream/scripted-qualification.json')
        env.setdefault('RAIL_MODEL_BUDGET_SCOPE','b-bootstrap-synthetic')
        env.setdefault('RAIL_MODEL_SCOPE_CAP_MICRO_USD','300000')
        env.setdefault('RAIL_MODEL_RUN_CAP_MICRO_USD','20000')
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
    for key,user in [('MIGRATOR','rail_migrator'),('API','lane_api'),('AGENT','lane_agent'),('EVIDENCE','lane_evidence'),('WORKSPACE','lane_workspace'),('WEB_SEARCH','lane_web'),('DEMO_ACQ','acq_writer'),
                     ('FETCH','lane_fetch'),('JOB','lane_jobs'),('ACQ_WORKER','lane_acquisition'),('DOC_WORKER','lane_documents'),('ADMIN_RO','lane_metadata')]:
        if not result.get('RAIL_'+key+'_DATABASE_URL'):
            result['RAIL_'+key+'_DATABASE_URL']=f'postgresql://{user}:{password}@database:5432/railway'
    if not result.get('RAIL_JOB_BACKEND'):
        result['RAIL_JOB_BACKEND']='thin-ledger'
    return result


def host_url(url,port):
    parts=urlsplit(url)
    if parts.hostname!='database': return url
    return urlunsplit(parts._replace(netloc=parts.netloc.rsplit('@',1)[0]+f'@127.0.0.1:{port}'))


def provision(env):
    with psycopg.connect(env['RAIL_MIGRATOR_DATABASE_URL'],autocommit=True) as db:
        roles={'lane_api':['app_rw','rail_result_reader','rail_agent_writer'], 'lane_agent':['rail_agent_writer','rail_result_reader'],
          'lane_evidence':['rail_stats_reader','rail_catalog_reader','rail_record_reader','rail_document_reader','rail_result_reader','rail_result_writer','rail_step_runner'],
          'lane_workspace':['rail_widget_writer','rail_result_reader','rail_step_runner'], 'lane_web':['rail_web_executor'],
          'lane_fetch':['rail_fetch_host'],'lane_jobs':['job_runner'],
          'lane_acquisition':['rail_worker_acq'],'lane_documents':['rail_worker_doc'],'lane_metadata':['admin_ro']}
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
            rate=rate_card_from_config(env['RAIL_MODEL_RATE_CARD'])
            if rate['provider_profile']!=env['RAIL_MODEL_PROFILE']:
                raise ValueError('Rate card does not match selected profile')
            if rate['model_id'] != '*' and not db.execute('SELECT 1 FROM ops.rate_card WHERE provider_profile=%s AND model_id=%s AND version=%s',
                    (rate['provider_profile'],rate['model_id'],rate['version'])).fetchone():
                keys=list(rate)
                db.execute(sql.SQL('INSERT INTO ops.rate_card({}) VALUES({})').format(
                    sql.SQL(',').join(map(sql.Identifier,keys)),sql.SQL(',').join(sql.Placeholder() for _ in keys)),list(rate.values()))


def check_unresolved(db, *, workspace_id, scope, identity):
    """Host-only admin check. API credentials never receive ledger read grants."""
    pending=db.execute("""SELECT count(*) FROM ops.admin_action a LEFT JOIN ops.model_call c ON c.id=a.request_id
        WHERE a.action='model_attempt_started' AND a.workspace_id=%s
        AND a.params->>'budget_scope'=%s AND a.params->>'prompt_version'=%s
        AND a.params->>'admitted'='true' AND (c.id IS NULL OR NOT c.usage_known OR c.response_artifact_sha IS NULL
            OR NOT EXISTS(SELECT 1 FROM ops.spend_entry s WHERE s.model_call_id=a.request_id AND s.kind='settlement'))""",
        (workspace_id,scope,'qualification/2:'+identity)).fetchone()[0]
    if pending: raise ValueError('Unresolved qualification attempts require operator reconciliation; no automatic repeat')


def qualification_available(env, path, identity=None):
    """Host verifies container-resolved identity and every recorded ledger attempt."""
    if not identity or not identity.get('record_matches') or not path.is_file(): return False
    try:
        record=json.loads(path.read_text())
        measurements=record['measurements']
        attempts=[m['attempt_id'] for m in measurements]
        if not (len(attempts)>=6 and len(set(attempts))==len(attempts) and all(attempts)
                and record['identity_sha256']==identity['identity_sha256']
                and record['workspace_id']==env['RAIL_DEMO_WORKSPACE_ID']
                and record['budget_scope']==env['RAIL_MODEL_BUDGET_SCOPE']
                and all(record['outcomes'].get(k) is True for k in (*CRITICAL,'repeat_prefix','forced_plan','forced_summary'))): return False
        with psycopg.connect(env['RAIL_MIGRATOR_DATABASE_URL']) as db:
            check_unresolved(db,workspace_id=record['workspace_id'],scope=record['budget_scope'],identity=record['identity_sha256'])
            rows=db.execute("""SELECT c.id,c.input_tokens,c.output_tokens,s.amount_micro_usd FROM ops.admin_action a JOIN ops.model_call c ON c.id=a.request_id
                JOIN ops.spend_entry s ON s.model_call_id=c.id AND s.kind='settlement'
                WHERE a.request_id=ANY(%s::uuid[]) AND a.params->>'budget_scope'=%s AND c.workspace_id=%s
                AND c.model_profile=%s AND c.model_id=%s AND c.status='ok' AND c.usage_known
                AND c.response_artifact_sha IS NOT NULL AND c.prompt_version=%s""",
                (attempts,record['budget_scope'],record['workspace_id'],identity['profile'],identity['model_id'],
                 'qualification/2:'+identity['identity_sha256'])).fetchall()
        actual={str(r[0]):(r[1],r[2],r[3]) for r in rows}
        return len(actual)==len(attempts) and all(actual.get(m['attempt_id'])==(m['usage']['input'],m['usage']['output'],m['cost']['settled']) for m in measurements)
    except (KeyError,TypeError,json.JSONDecodeError): return False


# Every model capability an active skill requires for routing eligibility.
# forced_plan also pins the planning schema; without it statistics is never eligible.
LIVE_QUALIFICATION_CHECKS = ('named_tool_choice', 'forced_final', 'forced_route', 'usage_fields',
                             'repeat_prefix', 'forced_plan', 'forced_summary')


def qualify_model():
    """Every capability probe uses the shared gateway and current scope cap."""
    from uuid import uuid4
    from railway_engine.db.serving import ServingStore
    from railway_engine.runtime.loop.host import admit, store_for
    from railway_engine.runtime.lifecycle import terminal
    from railway_engine.models.cli import main as qualify
    from railway_engine.models.composition import resolve_profile, identity_sha256
    from railway_engine.models.cli import require_live_configuration
    profile=resolve_profile()
    require_live_configuration(profile)
    if os.environ.get('RAIL_QUALIFICATION_PREFLIGHT')!=identity_sha256(profile):
        raise ValueError('Qualification requires host ledger preflight; start through scripts/dev')
    path=Path(os.environ['RAIL_MODEL_QUALIFICATION'])
    with psycopg.connect(os.environ['RAIL_API_DATABASE_URL'],autocommit=True) as db:
        c=dict(workspace_id=os.environ['RAIL_DEMO_WORKSPACE_ID'],user_id=os.environ['RAIL_DEMO_USER_ID'],
            conversation_id=None,agent_run_id=None,task_id=None,turn_id=None,tool_call_id=None,idempotency_key=str(uuid4()),
            origin='chat',base_version=None,task=None,source_asof=None,system_asof=None)
        c['conversation_id']=str(ServingStore(db).create_conversation(c,'Selected model text/tool qualification'))
        c,_,_=admit(db,c,'Qualify bounded selected model calls',str(uuid4()))
        ok=False
        try:
            result=qualify(['qualify','--live','--profiles',profile.name,'--checks',','.join(LIVE_QUALIFICATION_CHECKS),
                '--workspace-id',c['workspace_id'],'--agent-run-id',c['agent_run_id'],'--out',str(path.parent)])
            ok=result==0
        finally:
            store_for(db,c).finish(c,terminal(c['agent_run_id'],'completed' if ok else 'failed','model_qualification'))
        if not ok: raise ValueError('Model qualification failed; inspect sanitized qualification and ledger')
        print('Selected model text/tool qualification passed through the shared gateway',flush=True)


def scripted_qualification():
    """Current schema pins for the explicit synthetic demo transport only."""
    from railway_engine.models.composition import scripted_profile, profile_identity, identity_sha256
    from railway_engine.runtime.routing.model import routing_schema_sha256
    from railway_engine.ask.wire import planning_schema_sha256
    from railway_engine.runtime.loop.summary import summary_schema_sha256
    profile = scripted_profile()
    return dict(schema_version=2, **profile_identity(profile), identity_sha256=identity_sha256(profile),
        routing_schema_sha256=routing_schema_sha256(), planning_schema_sha256=planning_schema_sha256(),
        summary_schema_sha256=summary_schema_sha256(),
        qualified_at=datetime.now(UTC).isoformat(), outcomes=dict(tool_calling=True, named_tool_choice=True,
        forced_final=True, forced_route=True, forced_plan=True, forced_summary=True, usage_fields=True,
        input_token_upper_bound=262144, concurrency=1), measurements=[],
        limitation='SYNTHETIC scripted transport only; no real model call')


def start(root, *, overlays=(), services=SERVICES):
    marker=Path(os.environ.get('RAIL_EXTERNAL_DRIVE_MARKER') or default_marker()).expanduser()
    if not marker.is_file(): raise ValueError('external drive marker missing; mount the external drive before starting')
    public=model_environment(dict(os.environ),root)
    if not public.get('RAIL_RUNTIME_IMAGE'): raise ValueError('RAIL_RUNTIME_IMAGE must name the current verified runtime image')
    scripted=public['RAIL_MODEL_PROFILE']=='scripted'
    if not scripted:
        from railway_engine.models.settings import budget_limits_from_environment
        for key in ('RAIL_MODEL_BUDGET_SCOPE','RAIL_MODEL_SCOPE_CAP_MICRO_USD','RAIL_MODEL_RUN_CAP_MICRO_USD'):
            if not public.get(key): raise ValueError(key+' is required for live model startup')
        budget_limits_from_environment(public)
    env=local_environment(public)
    env['RAIL_EXTERNAL_DRIVE_MARKER']=str(marker.resolve())
    env.setdefault('COMPOSE_PROJECT_NAME','railway-engine')
    env.setdefault('RAIL_POSTGRES_PORT','55411');env.setdefault('RAIL_WEB_PORT','3000')
    env.setdefault('RAIL_RUNTIME','engine');env.setdefault('RAIL_PUBLIC_ORIGIN','http://localhost:'+env['RAIL_WEB_PORT'])
    env.setdefault('RAIL_RAW_ROOT',str(data_root()/'raw'))
    raw=Path(env['RAIL_RAW_ROOT']).expanduser().resolve()
    if not raw.is_dir() or not raw.is_relative_to(marker.resolve().parent): raise ValueError('raw root must stay on the external drive')
    env['RAIL_RAW_ROOT']=str(raw)
    env['RAIL_OUTPUT_ROOT']=str(Path(env.get('RAIL_OUTPUT_ROOT',root/'output')).resolve())
    output=Path(env['RAIL_OUTPUT_ROOT'])/'checkpoint/stream';output.mkdir(parents=True,exist_ok=True)
    env['RAIL_DEMO_RESULT']=str(output/'demo-data.json')
    from infra.containers.platform_ops import migration_files
    migration_files(root)
    command=['docker','compose','--env-file',os.devnull,'-p',env['COMPOSE_PROJECT_NAME'],'--profile','system','-f',str(root/'compose.yaml')]
    if scripted: command += ['-f',str(root/'src/railway_engine/api/stream/compose.scripted.yaml')]
    for overlay in overlays: command += ['-f',str(overlay)]
    def run(args, capture=False):
        return subprocess.run(command+args,env=env,cwd=root,check=True,text=True,capture_output=capture)
    run(['up','-d','--no-deps','--wait','database'])
    run(['run','--rm','--no-deps','extension-probe'])
    run(['run','--rm','--no-deps','migrate'])
    local={k:host_url(v,env['RAIL_POSTGRES_PORT']) if k.endswith('_DATABASE_URL') else v for k,v in env.items()}
    provision(local)
    run(['run','--rm','--no-deps','jobs-setup'])
    subprocess.run([sys.executable,'-m','railway_engine','bootstrap','load'],env=local,cwd=root,check=True)
    loaded=json.loads(Path(env['RAIL_DEMO_RESULT']).read_text())
    with psycopg.connect(local['RAIL_MIGRATOR_DATABASE_URL'],autocommit=True) as db:
        from psycopg.types.json import Jsonb
        policy=json.loads((root/'config/roles.yaml').read_text())['external_search']
        db.execute('SELECT ops.web_policy_set(%s,%s)',(Jsonb(dict(workspace_id=loaded['workspace_id'],user_id=loaded['actor_id'])),Jsonb(policy)))
        env['RAIL_MODEL_SOURCE_ID']=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
    env.update(RAIL_DEMO_WORKSPACE_ID=loaded['workspace_id'],RAIL_DEMO_USER_ID=loaded['actor_id'])
    local.update(RAIL_DEMO_WORKSPACE_ID=loaded['workspace_id'],RAIL_DEMO_USER_ID=loaded['actor_id'])
    if scripted:
        qualification=scripted_qualification()
        (output/'scripted-qualification.json').write_text(json.dumps(qualification)+'\n')
        print('No real model call: synthetic smoke provider.',flush=True)
    else:
        qualification=Path(env['RAIL_MODEL_QUALIFICATION'])
        if not qualification.is_relative_to('/rail/output'):
            raise ValueError('Qualification record must be under the mounted /rail/output')
        host_qualification=Path(env['RAIL_OUTPUT_ROOT'])/qualification.relative_to('/rail/output')
        # Selected files are opened by this process in the actual API container.
        identity=json.loads(run(['run','--rm','--no-deps','api','python','-m','railway_engine','bootstrap','profile-check',
            '--record',str(qualification)],capture=True).stdout)
        from railway_engine.models.settings import rate_card_from_config, Profile
        rate=rate_card_from_config(env['RAIL_MODEL_RATE_CARD'], profile=Profile(
            identity['profile'], identity['profile'], identity['model_id'], None))
        if rate['model_id']!=identity['model_id'] or rate['provider_profile']!=identity['profile']:
            raise ValueError('Reviewed rate card does not match container model')
        # Hold one scope/identity lock until qualification finishes, preventing two
        # concurrent launchers from admitting duplicate qualification runs.
        with psycopg.connect(local['RAIL_MIGRATOR_DATABASE_URL'],autocommit=True) as db:
            if not db.execute('SELECT 1 FROM ops.rate_card WHERE provider_profile=%s AND model_id=%s AND version=%s',
                    (rate['provider_profile'],rate['model_id'],rate['version'])).fetchone():
                keys=list(rate)
                db.execute(sql.SQL('INSERT INTO ops.rate_card({}) VALUES({})').format(
                    sql.SQL(',').join(map(sql.Identifier,keys)),sql.SQL(',').join(sql.Placeholder() for _ in keys)),list(rate.values()))
            lock='qualification:'+loaded['workspace_id']+':'+env['RAIL_MODEL_BUDGET_SCOPE']+':'+identity['identity_sha256']
            db.execute('SELECT pg_advisory_lock(hashtextextended(%s,0))',(lock,))
            check_unresolved(db,workspace_id=loaded['workspace_id'],scope=env['RAIL_MODEL_BUDGET_SCOPE'],identity=identity['identity_sha256'])
            if qualification_available(local,host_qualification,identity):
                print('Reusing verified ledgered qualification; no additional calls',flush=True)
            else:
                env['RAIL_QUALIFICATION_PREFLIGHT']=identity['identity_sha256']
                run(['run','--rm','--no-deps','api','python','-m','railway_engine','bootstrap','qualify','--profile',env['RAIL_MODEL_PROFILE']])
                # A fresh record may have unknown server revisions, requiring a new
                # qualification next startup. Verify this run's ledger now.
                identity['record_matches']=True
                if not qualification_available(local,host_qualification,identity):
                    raise ValueError('Qualification ledger verification failed')
    run(['up','-d','--no-build','--no-deps','--force-recreate','--wait','--wait-timeout','120',*services])
    (output/'startup.json').write_text(json.dumps(dict(project=env['COMPOSE_PROJECT_NAME'],services=services,runtime=env['RAIL_RUNTIME'],scripted_provider=scripted,
      workspace_id=loaded['workspace_id'],user_id=loaded['actor_id'],counts=loaded['counts']))+'\n')
    print('Answer path healthy at '+env['RAIL_PUBLIC_ORIGIN'],flush=True)


if __name__=='__main__':
    if sys.argv[1:]!=['qualify']: raise SystemExit('Only qualify is available')
    qualify_model()
