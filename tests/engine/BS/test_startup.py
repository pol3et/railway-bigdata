"""The launcher handles public paths; provider configuration stays in consumers."""
import json
import os
from pathlib import Path
import subprocess

import pytest
from railway_engine.api.stream import bootstrap
from railway_engine.models.settings import ModelUnavailable

ROOT=Path(__file__).resolve().parents[3]


def test_course_startup_preserves_caps_and_does_not_read_files(tmp_path):
    card=tmp_path/'reviewed-course.json'
    card.write_text(json.dumps(json.loads((ROOT/'config/models/gpt-6-luna.rate.json').read_text()) |
        {'provider_profile':'course','model_id':'Qwen-test'}))
    env=bootstrap.model_environment(dict(RAIL_MODEL_PROFILE='course',RAIL_COURSE_ENV_FILE='/not-read/course',
        RAIL_HOSTED_ENV_FILE='/not-read/hosted',RAIL_MODEL_BUDGET_SCOPE='owner',
        RAIL_MODEL_SCOPE_CAP_MICRO_USD='12000',RAIL_MODEL_RUN_CAP_MICRO_USD='6000',RAIL_MODEL_RATE_CARD=str(card)),ROOT)
    assert env['RAIL_DEMO_SCRIPTED_PROVIDER']=='0'
    assert env['RAIL_MODEL_SCOPE_CAP_MICRO_USD']=='12000'
    assert env['RAIL_MODEL_RUN_CAP_MICRO_USD']=='6000'
    assert env['RAIL_MODEL_BUDGET_SCOPE']=='owner'
    assert env['RAIL_CONTAINER_COURSE_ENV_FILE']=='/run/railway/course.env'
    assert env['RAIL_CONTAINER_HOSTED_ENV_FILE']==''
    assert env['RAIL_HOSTED_ENV_FILE']==''
    assert env['RAIL_MODEL_QUALIFICATION'].endswith('/course.json')


def test_explicit_live_is_never_downgraded_to_scripted():
    env=bootstrap.model_environment({'RAIL_MODEL_PROFILE':'hosted'},ROOT)
    assert env['RAIL_DEMO_SCRIPTED_PROVIDER']=='0'
    with pytest.raises(ModelUnavailable): bootstrap.model_environment({'RAIL_MODEL_PROFILE':'typo'},ROOT)


def test_live_compose_is_complete_without_smoke_overlay(tmp_path):
    file=tmp_path/'synthetic.txt';file.write_text('synthetic only')
    env={k:v for k,v in os.environ.items() if not k.startswith(('RAIL_','COMPOSE_'))}
    env.update(RAIL_MODEL_PROFILE='course',RAIL_COURSE_ENV_FILE=str(file),RAIL_CONTAINER_COURSE_ENV_FILE='/run/railway/course.env',RAIL_EXTERNAL_DRIVE_MARKER=str(tmp_path/'README.md'))
    result=subprocess.run(['docker','compose','--env-file','/dev/null','--profile','system','-f','compose.yaml','config','--format','json'],cwd=ROOT,env=env,text=True,capture_output=True,check=True)
    api=json.loads(result.stdout)['services']['api']
    mounted=next(v for v in api['volumes'] if v['target']=='/run/railway/course.env')
    assert mounted['source']==str(file) and mounted['read_only'] and not mounted['bind']['create_host_path']
    assert api['environment'].get('RAIL_COURSE_API_KEY') is None
    assert api['environment']['RAIL_MODEL_PROFILE']=='course'
    assert not api['environment']['RAIL_MODEL_RATE_CARD']
    assert next(v for v in api['volumes'] if v['target']=='/root/railway-data/README.md')['source']==str(tmp_path/'README.md')


def test_no_packet_or_executable_loader_in_tracked_startup():
    text=(ROOT/'src/railway_engine/api/stream/bootstrap.py').read_text()
    assert 'RAIL_DEMO_LOADER' not in text
    assert '.ship' not in text
    assert 'eng-int-runtime:local' not in text


def test_selected_identity_display():
    from railway_engine.models import composition
    assert hasattr(composition,'profile_display'), 'Selected identity display missing'
    assert composition.profile_display({'RAIL_MODEL_PROFILE':'scripted'})=={'model':'scripted-test','model_notice':'Scripted model · no real model call'}
    from test_profiles import course_env
    assert composition.profile_display(course_env() | {'RAIL_HOSTED_MODEL':'unrelated'})['model']=='Qwen-test'


def test_health_refuses_explicit_live_without_matching_record(monkeypatch):
    from fastapi.testclient import TestClient
    from railway_engine.api.stream.http import create_app
    from test_profiles import course_env
    for key,value in course_env().items(): monkeypatch.setenv(key,value)
    monkeypatch.setenv('RAIL_MODEL_QUALIFICATION','/missing-record')
    # The host runs bounded maintenance during lifespan even for health checks.
    from infra.containers.test_support import migrated_test_database
    from railway_engine.api.stream.store import Store
    import psycopg
    with migrated_test_database(None,'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        with psycopg.connect(url) as db:
            scope=dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
                user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]))
        with TestClient(create_app(Store(url,url,**scope))) as client:
            assert client.get('/health').status_code==503


def test_hosted_startup_routes_default_card_into_container(tmp_path):
    env=bootstrap.model_environment({'RAIL_MODEL_PROFILE':'hosted','RAIL_HOSTED_ENV_FILE':'/not-read/hosted'},ROOT)
    assert Path(env['RAIL_MODEL_RATE_CARD'])==ROOT/'config/models/gpt-6-luna.rate.json'
    # The mounted path stays explicit only inside the consuming container.
    public={k:v for k,v in os.environ.items() if not k.startswith(('RAIL_','COMPOSE_'))}
    public.update(env)
    rendered=subprocess.run(['docker','compose','--env-file','/dev/null','--profile','system','-f','compose.yaml','config','--format','json'],
        cwd=ROOT,env=public,text=True,capture_output=True,check=True)
    api=json.loads(rendered.stdout)['services']['api']
    mount=next(v for v in api['volumes'] if v['target']=='/run/railway/rate-card.json')
    assert mount['source']==str(ROOT/'config/models/gpt-6-luna.rate.json') and mount['read_only']
    assert api['environment']['RAIL_MODEL_RATE_CARD']=='/run/railway/rate-card.json'


def test_profile_only_startup_switch_routes_free_course_card():
    env={'RAIL_MODEL_PROFILE':'hosted'}
    bootstrap.model_environment(env,ROOT)
    course=bootstrap.model_environment(env | {'RAIL_MODEL_PROFILE':'course'},ROOT)
    assert Path(course['RAIL_MODEL_RATE_CARD'])==ROOT/'config/models/course.rate.json'
    assert course.get('RAIL_COURSE_ALLOW_HTTP', '0') == '0'
