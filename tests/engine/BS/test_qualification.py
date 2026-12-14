"""Identity admission and real HTTP envelopes against a local synthetic endpoint."""
import copy
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from uuid import uuid4

import pytest

from railway_engine.models.composition import resolve_profile, record_matches
from railway_engine.models.qualification import qualify
from railway_engine.models.settings import ModelUnavailable
from railway_engine.models.transport import HTTPTransport, build_request
from test_profiles import course_env


def qualification_arguments(name):
    if name == 'summary_draft':
        from railway_engine.runtime.loop.summary import qualification_draft
        return qualification_draft()
    if name == 'submit_plan':
        from railway_engine.ask.wire import encode_ask
        from tests.engine.AP.fixtures import ask
        return dict(ask=encode_ask(ask()), patch=None, base_ref=None)
    if name == 'route_decision':
        return dict(skill_id='statistics', second_choice=None, lookups=[dict(text='Hungary', kind='geo')])
    return {'ok': True}


def probe(case,payload):
    return dict(tool_call={'name':payload['name'],'arguments':qualification_arguments(payload['name'])},output='ok',
                observed=True,usage={'input':3,'output':2,'cached':None},attempt_id=str(uuid4()),cost={'settled':1})


def qualified():
    p=resolve_profile(course_env())
    return p, qualify(p,probe,cases=['named_tool_choice','forced_final','forced_route','usage_fields','repeat_prefix'],fail_fast=True)


def test_record_binds_independent_identity_and_both_repeat_attempts():
    p,record=qualified()
    assert record['schema_version']==2
    assert record_matches(p,record,startup=True)
    assert len(record['measurements'])==6
    assert len({m['attempt_id'] for m in record['measurements']})==6
    assert record['outcomes']['observed_prefix_caching'] is None
    assert record['outcomes']['image_input'] is None
    assert record['configured_limits']['input_token_upper_bound']==4096
    assert 'synthetic' not in json.dumps(record)


@pytest.mark.parametrize('field,value', [('RAIL_COURSE_BASE_URL','https://different.example/v1'),('RAIL_COURSE_MODEL','new'),
    ('RAIL_COURSE_MODEL_REVISION','new'),('RAIL_COURSE_SERVER_REVISION','new'),('RAIL_COURSE_TEMPLATE_REVISION','new'),
    ('RAIL_COURSE_INPUT_TOKEN_UPPER_BOUND','8192')])
def test_stale_identity_is_never_read_as_configuration(field,value):
    _,record=qualified()
    with pytest.raises(ModelUnavailable): resolve_profile(course_env() | {field:value},record=record)


def test_missing_revisions_require_startup_requalification():
    env=course_env(); env.pop('RAIL_COURSE_SERVER_REVISION')
    p=resolve_profile(env)
    record=qualify(p,probe,cases=['named_tool_choice','forced_final','forced_route','usage_fields'])
    assert not record_matches(p,record,startup=True)
    assert record_matches(p,record)


def test_repeat_prefix_unknown_first_outcome_does_not_send_again():
    calls=[]
    def unknown(case,payload):
        calls.append(case)
        return dict(output='ok',usage=None,cost={'settled':None},attempt_id=str(uuid4()))
    result=qualify(resolve_profile(course_env()),unknown,cases=['repeat_prefix'],fail_fast=True)
    assert calls==['repeat_prefix']
    assert result['outcomes']['repeat_prefix'] is not True


def test_failed_qualification_does_not_replace_active(tmp_path):
    from railway_engine.models.cli import main
    active=tmp_path/'course.json'; active.write_text('retained-active')
    result=main(['qualify','--profiles','course','--out',str(tmp_path)],profiles={'course':resolve_profile(course_env())})
    assert result==2
    assert active.read_text()=='retained-active'
    assert list(tmp_path.glob('course.failed-*.json'))


@pytest.fixture
def endpoint():
    requests=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_POST(self):
            payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            requests.append((self.path,payload))
            mode=self.server.mode
            if isinstance(mode,int):
                self.send_response(mode);self.end_headers();return
            selected=payload.get('tool_choice',{})
            choice='submit_plan' if selected=='required' else selected.get('function',{}).get('name')
            calls=[{'id':'c1','type':'function','function':{'name':choice,'arguments':json.dumps(qualification_arguments(choice))}}] if choice else []
            if mode=='multiple': calls*=2
            if mode=='bad-args': calls[0]['function']['arguments']='not-json'
            body={'choices':[{'message':{'content':None if calls else 'ok','tool_calls':calls}}],
                  'usage':{'prompt_tokens':3,'completion_tokens':2,'prompt_tokens_details':{'cached_tokens':0,'cache_write_tokens':0}}}
            if mode=='partial-usage': body['usage'].pop('prompt_tokens_details')
            data=b'not-json' if mode=='malformed' else b'x'*4000001 if mode=='large' else json.dumps(body).encode()
            self.send_response(200);self.send_header('Content-Length',str(len(data)));self.end_headers()
            try: self.wfile.write(data)
            except (BrokenPipeError,ConnectionResetError): pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);server.mode='ok'
    thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    p=resolve_profile(course_env() | {'RAIL_COURSE_BASE_URL':f'http://127.0.0.1:{server.server_port}/v1/chat/completions', 'RAIL_COURSE_ALLOW_HTTP':'1'})
    try: yield p, server, requests
    finally: server.shutdown();server.server_close();thread.join()


def test_actual_chat_wire_envelope(endpoint):
    p,server,requests=endpoint
    payload=build_request(p,[{'role':'user','content':'ok'}],[{'name':'check','parameters':{'type':'object'}}],None,None,64,'check')
    result=HTTPTransport()(p,payload)
    assert result['tool_call']['arguments']=={'ok':True}
    assert requests[0][0]=='/v1/chat/completions'
    assert requests[0][1]['tools'][0]['function']['name']=='check'
    assert requests[0][1]['tool_choice']=={'type':'function','function':{'name':'check'}}


@pytest.mark.parametrize('mode',[401,429,500,302,'malformed','large'])
def test_http_failures_never_retry(endpoint,mode):
    p,server,requests=endpoint;server.mode=mode
    with pytest.raises(Exception): HTTPTransport()(p,build_request(p,[],None,None,None,64))
    assert len(requests)==1


@pytest.mark.parametrize('mode',['multiple','bad-args'])
def test_malformed_tool_response_is_rejected(endpoint,mode):
    p,server,requests=endpoint;server.mode=mode
    result=HTTPTransport()(p,build_request(p,[],[{'name':'check','parameters':{'type':'object'}}],None,None,64,'check'))
    assert result['validation_error']
    assert len(requests)==1


def test_rate_card_unknown_or_wrong_profile_is_not_free(tmp_path):
    from railway_engine.models.settings import rate_card_from_config
    p=resolve_profile(course_env())
    path=tmp_path/'rate.json'
    path.write_text(json.dumps({'provider_profile':'hosted','model_id':p.model_id}))
    with pytest.raises(ModelUnavailable): rate_card_from_config(path,profile=p)
    path.write_text(json.dumps({'provider_profile':'course','model_id':p.model_id,'version':'1','verified_on':'2026-11-16',
        'input_micro_usd_per_million':0,'cached_micro_usd_per_million':0,'cache_write_micro_usd_per_million':0,
        'output_micro_usd_per_million':0,'source_note':'No price supplied'}))
    with pytest.raises(ModelUnavailable): rate_card_from_config(path,profile=p)

@pytest.fixture
def qualification_database():
    from infra.containers.test_support import migrated_test_database
    with migrated_test_database(None,'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        yield url




def response_storage_failure_worker(channel,death,deadline):
    """Install the storage fault inside the spawned process, not its parent."""
    from railway_engine.models.bounded_io import _worker
    from railway_engine.runtime.loop.host import ModelStorage
    original=ModelStorage.put
    def fail_response(self,stream,metadata):
        position=stream.tell()
        value=json.load(stream)
        stream.seek(position)
        if 'attempt_id' in value:
            raise OSError('Synthetic storage interruption')
        return original(self,stream,metadata)
    ModelStorage.put=fail_response
    _worker(channel,death,deadline)


@pytest.mark.parametrize('name,partial_usage',[('course',False),('hosted',False),('course',True),('course','storage')])
def test_cli_qualifies_selected_profile_through_real_ledger(qualification_database,endpoint,tmp_path,monkeypatch,name,partial_usage):
    database=qualification_database
    import os
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    from railway_engine.db.serving import ServingStore
    from railway_engine.runtime.loop.host import admit
    from railway_engine.models.cli import main
    from railway_engine.api.stream.bootstrap import qualification_available
    from railway_engine.bootstrap.cli import profile_check
    p,server,requests=endpoint
    if partial_usage is True: server.mode='partial-usage'
    if partial_usage=='storage':
        from railway_engine.models import bounded_io
        monkeypatch.setattr(bounded_io,'_worker',response_storage_failure_worker)
    for key in list(os.environ):
        if key.startswith('RAIL_') and key not in ('RAIL_TEST_DATABASE_URL','RAIL_TEST_LANE'): monkeypatch.delenv(key)
    # The real planning schema needs the same bounded capacity as the scripted
    # application profile; the tiny metadata-only fixture cannot admit it.
    env=course_env() | {'RAIL_COURSE_BASE_URL':p.base_url,'RAIL_COURSE_ALLOW_HTTP':'1',
                        'RAIL_COURSE_INPUT_TOKEN_UPPER_BOUND':'262144'}
    if name=='hosted':
        env={'RAIL_MODEL_PROFILE':'hosted','RAIL_HOSTED_API_KEY':'synthetic','RAIL_HOSTED_SERVER_REVISION':'stub/1',
             'RAIL_HOSTED_TEMPLATE_REVISION':'stub/1'}
        import httpx
        original=httpx.AsyncClient
        def response(request):
            payload=json.loads(request.content);requests.append((request.url.path,payload))
            selected=payload.get('tool_choice',{})
            choice='submit_plan' if selected=='required' else selected.get('name')
            output=[{'type':'function_call','name':choice,'arguments':json.dumps(qualification_arguments(choice)),'call_id':'x'}] if choice else [
                {'type':'message','content':[{'type':'output_text','text':'ok'}]}]
            return httpx.Response(200,json={'output':output,'usage':{'input_tokens':3,'output_tokens':2,
                'input_tokens_details':{'cached_tokens':0,'cache_write_tokens':0}}})
        monkeypatch.setattr(httpx,'AsyncClient',lambda **kwargs: original(**kwargs,transport=httpx.MockTransport(response)))
    for key,value in env.items(): monkeypatch.setenv(key,value)
    profile=resolve_profile()
    rate=dict(provider_profile=name,model_id=profile.model_id,version='synthetic-bs-'+uuid4().hex,
        input_micro_usd_per_million=1000,cached_micro_usd_per_million=1000,cache_write_micro_usd_per_million=1000,
        output_micro_usd_per_million=1000,source_note='Synthetic stub rates; no external provider')
    ratefile=tmp_path/'rate.json';ratefile.write_text(json.dumps(rate | {'verified_on':'2026-11-16'}))
    raw=tmp_path/'raw';raw.mkdir();marker=tmp_path/'README.md';marker.write_text('Synthetic storage')
    from railway_engine.models.settings import rate_card_from_config
    rate=rate_card_from_config(None if name=='course' else ratefile,profile=profile)
    with psycopg.connect(database,autocommit=True) as db:
        keys=list(rate)
        db.execute(sql.SQL('INSERT INTO ops.rate_card({}) VALUES({})').format(sql.SQL(',').join(map(sql.Identifier,keys)),
            sql.SQL(',').join(sql.Placeholder() for _ in keys)),list(rate.values()))
        ctx=dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
            user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]),
            conversation_id=None,agent_run_id=None,task_id=None,turn_id=None,tool_call_id=None,idempotency_key=str(uuid4()),
            origin='chat',base_version=None,task=None,source_asof=None,system_asof=None)
        ctx['conversation_id']=str(ServingStore(db).create_conversation(ctx,'Synthetic qualification'))
        ctx,_,_=admit(db,ctx,'Qualify selected profile',str(uuid4()))
        source=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
    config=dict(RAIL_API_DATABASE_URL=make_conninfo(database,options='-c role=rail_agent_writer'),RAIL_MODEL_SOURCE_ID=source,
        RAIL_RAW_ROOT=str(raw),RAIL_EXTERNAL_DRIVE_MARKER=str(marker),RAIL_MODEL_BUDGET_SCOPE='bs-'+uuid4().hex,
        RAIL_MODEL_SCOPE_CAP_MICRO_USD='20000',RAIL_MODEL_RUN_CAP_MICRO_USD='10000',RAIL_MODEL_RATE_CARD=str(ratefile))
    if name=='course': config.pop('RAIL_MODEL_RATE_CARD')
    for key,value in config.items(): monkeypatch.setenv(key,value)
    connect=psycopg.connect
    def scoped_connect(dsn,**kwargs):
        if dsn==config['RAIL_API_DATABASE_URL']:
            kwargs['options']=kwargs.get('options','')+' -c role=rail_agent_writer'
        return connect(dsn,**kwargs)
    monkeypatch.setattr(psycopg,'connect',scoped_connect)
    result=main(['qualify','--live','--profiles',name,'--checks','named_tool_choice,forced_final,forced_route,usage_fields,repeat_prefix,forced_plan,forced_summary',
        '--workspace-id',ctx['workspace_id'],'--agent-run-id',ctx['agent_run_id'],'--out',str(tmp_path)])
    if partial_usage:
        assert result==2 and len(requests)==1
        from railway_engine.api.stream.bootstrap import check_unresolved
        from railway_engine.models.composition import identity_sha256
        with psycopg.connect(database) as db:
            if partial_usage=='storage':
                assert db.execute("SELECT count(*) FROM ops.spend_entry WHERE agent_run_id=%s AND kind='release'",(ctx['agent_run_id'],)).fetchone()[0]==0
                failed=json.loads(next(tmp_path.glob('course.failed-*.json')).read_text())
                assert failed['measurements'][0]['attempt_id']
            with pytest.raises(ValueError,match='reconciliation'):
                check_unresolved(db,workspace_id=ctx['workspace_id'],scope=config['RAIL_MODEL_BUDGET_SCOPE'],identity=identity_sha256(profile))
        return
    failed=list(tmp_path.glob(f'{name}.failed-*.json'))
    assert result==0, str([{k:v for k,v in json.loads(path.read_text())['outcomes'].items() if v is False} for path in failed])
    assert len(requests)==8
    record=tmp_path/f'{name}.json'
    identity=profile_check(record)
    public=config | {'RAIL_MIGRATOR_DATABASE_URL':database,'RAIL_DEMO_WORKSPACE_ID':ctx['workspace_id']}
    assert qualification_available(public,record,identity)
    assert not qualification_available(public | {'RAIL_MODEL_BUDGET_SCOPE':'wrong'},record,identity)
    assert not qualification_available(public | {'RAIL_DEMO_WORKSPACE_ID':str(uuid4())},record,identity)
    with psycopg.connect(database) as db:
        assert db.execute('SELECT count(*) FROM ops.model_call WHERE agent_run_id=%s',(ctx['agent_run_id'],)).fetchone()[0]==8
        if name=='course':
            entries=db.execute('SELECT amount_micro_usd FROM ops.spend_entry WHERE agent_run_id=%s', (ctx['agent_run_id'],)).fetchall()
            assert entries and all(row[0] == 0 for row in entries)


def test_qualification_record_validates_against_packaged_schema():
    from importlib.resources import files
    from jsonschema import validate
    schema=files('railway_engine.models').joinpath('qualification.schema.json')
    assert schema.is_file(), 'Versioned qualification schema missing'
    _,record=qualified()
    validate(record,json.loads(schema.read_text()))


def test_repeat_probe_measures_fresh_calls_without_requiring_identical_generation():
    replies=iter(['{"ok":true}', '{ "ok": true }'])
    def fresh(case,payload):
        return {'output':next(replies),'attempt_id':str(uuid4()),'cost':{'settled':1},'usage':{'cached':None}}
    record=qualify(resolve_profile(course_env()),fresh,cases=['repeat_prefix'],fail_fast=True)
    assert record['outcomes']['repeat_prefix'] is True
    assert len({m['attempt_id'] for m in record['measurements']})==2
    assert record['outcomes']['observed_prefix_caching'] is None
