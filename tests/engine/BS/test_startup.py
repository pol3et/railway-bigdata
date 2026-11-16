"""The launcher handles public paths; provider configuration stays in consumers."""
import json
import os
from pathlib import Path
import subprocess

import pytest
from railway_engine.api.stream import bootstrap
from railway_engine.models.settings import ModelUnavailable

ROOT=Path(__file__).resolve().parents[3]


def test_course_startup_preserves_caps_and_does_not_read_files():
    env=bootstrap.model_environment(dict(RAIL_MODEL_PROFILE='course',RAIL_COURSE_ENV_FILE='/not-read/course',
        RAIL_HOSTED_ENV_FILE='/not-read/hosted',RAIL_MODEL_BUDGET_SCOPE='owner',
        RAIL_MODEL_SCOPE_CAP_MICRO_USD='12000',RAIL_MODEL_RUN_CAP_MICRO_USD='6000'),ROOT)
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
    assert next(v for v in api['volumes'] if v['target']=='/root/t9/README.md')['source']==str(tmp_path/'README.md')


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
    # No requests need the store: health is an independent readiness gate.
    from types import SimpleNamespace
    with TestClient(create_app(SimpleNamespace(reconcile=lambda: None))) as client:
        assert client.get('/health').status_code==503
