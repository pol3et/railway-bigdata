"""Public launcher configuration must never read the owner's credential file."""
from pathlib import Path
import json
import os
import subprocess

import pytest

from railway_engine.api.stream import bootstrap

ROOT=Path(__file__).resolve().parents[3]


def test_explicit_hosted_file_selects_real_entry_and_public_low_defaults(tmp_path, monkeypatch):
    owner=tmp_path/'owner.env'
    owner.touch()
    original=Path.read_text
    def forbid_owner(path,*args,**kwargs):
        if path==owner: raise AssertionError('Launcher read owner credentials')
        return original(path,*args,**kwargs)
    monkeypatch.setattr(Path,'read_text',forbid_owner)
    env=bootstrap.model_environment({'RAIL_HOSTED_ENV_FILE':str(owner)},ROOT)
    assert env['RAIL_STREAM_ENTRY']=='-m'
    assert env['RAIL_STREAM_MODULE']=='railway_engine'
    assert env['RAIL_HOSTED_MODEL']=='gpt-6-luna'
    assert env['RAIL_HOSTED_REASONING_EFFORT']=='low'
    assert env['RAIL_HOSTED_BASE_URL']=='https://api.openai.com/v1'
    assert env['RAIL_HOSTED_ENV_FILE']==str(owner)
    assert env['RAIL_CONTAINER_HOSTED_ENV_FILE']=='/run/railway/hosted.env'
    assert 'RAIL_MODEL_BUDGET_SCOPE' not in env
    assert 'RAIL_MODEL_SCOPE_CAP_MICRO_USD' not in env
    assert 'RAIL_HOSTED_API_KEY' not in env
    override=bootstrap.model_environment({'RAIL_HOSTED_ENV_FILE':str(owner),'RAIL_HOSTED_REASONING_EFFORT':'medium'},ROOT)
    assert override['RAIL_HOSTED_REASONING_EFFORT']=='medium'


def test_without_hosted_configuration_uses_notice_and_no_live_loader():
    env=bootstrap.model_environment({},ROOT)
    assert env['RAIL_DEMO_SCRIPTED_PROVIDER']=='1'
    assert env['RAIL_MODEL_NOTICE']=='Scripted model · no real model call'
    assert env['RAIL_STREAM_ENTRY']=='tests/engine/ST/test_server.py'
    assert env['RAIL_HOSTED_MODEL']=='scripted-test'
    assert env['RAIL_HOSTED_REASONING_EFFORT']==''
    assert env['RAIL_CONTAINER_HOSTED_ENV_FILE']==''


def test_compose_keeps_owner_file_read_only_and_avoids_empty_key_shadow(tmp_path):
    # Compose config is evaluated only with synthetic values; no real credentials.
    owner=tmp_path/'owner.env';owner.touch()
    env={k:v for k,v in os.environ.items() if not k.startswith(('RAIL_','COMPOSE_'))}
    env.update(RAIL_HOSTED_ENV_FILE=str(owner),RAIL_CONTAINER_HOSTED_ENV_FILE='/run/railway/hosted.env')
    result=subprocess.run(['docker','compose','--env-file','/dev/null','--profile','system','-f','compose.yaml','-f','src/railway_engine/api/stream/compose.scripted.yaml','config','--format','json'],cwd=ROOT,env=env,text=True,capture_output=True,check=True)
    api=json.loads(result.stdout)['services']['api']
    mounted=next(v for v in api['volumes'] if v['target']=='/run/railway/hosted.env')
    assert mounted['source']==str(owner) and mounted['read_only'] is True
    assert mounted['bind']['create_host_path'] is False
    assert api['environment']['RAIL_HOSTED_ENV_FILE']=='/run/railway/hosted.env'
    assert api['environment'].get('RAIL_HOSTED_API_KEY') is None


def test_live_scope_can_reserve_the_qualified_context_within_attempt_cap():
    from railway_engine.models.settings import budget_limits_from_environment
    limits=budget_limits_from_environment({'RAIL_MODEL_BUDGET_SCOPE':'b-xweb-live','RAIL_MODEL_SCOPE_CAP_MICRO_USD':'300000'})
    assert limits==dict(budget_scope='b-xweb-live',scope_cap_micro_usd=300000,run_cap_micro_usd=100000)


def test_evidence_runtime_receives_all_frozen_manifest_reader_capabilities(monkeypatch):
    from contextlib import nullcontext
    from types import SimpleNamespace
    statements=[]
    class Database:
        def execute(self,query,params=None):
            statements.append(query.as_string() if hasattr(query,'as_string') else query)
            return SimpleNamespace(fetchone=lambda: (True,))
    monkeypatch.setattr(bootstrap.psycopg,'connect',lambda *args,**kwargs:nullcontext(Database()))
    bootstrap.provision(dict(RAIL_MIGRATOR_DATABASE_URL='postgresql://fixture',
        RAIL_POSTGRES_PASSWORD='synthetic-only',RAIL_DEMO_SCRIPTED_PROVIDER='1'))
    for capability in ('rail_stats_reader','rail_catalog_reader','rail_record_reader','rail_document_reader'):
        assert f'GRANT "{capability}" TO "lane_evidence" WITH INHERIT TRUE' in statements


def test_scripted_startup_qualification_admits_current_routing_and_planning(tmp_path, monkeypatch):
    """Catch startup claiming forced tools without the schema pins they require."""
    from contextlib import nullcontext
    from types import SimpleNamespace
    from uuid import uuid4
    from railway_engine.models import Gateway
    from railway_engine.models.composition import scripted_profile
    from railway_engine.models.settings import load_settings

    for key in tuple(os.environ):
        if key.startswith(('RAIL_', 'COMPOSE_')):
            monkeypatch.delenv(key)
    marker = tmp_path / 'README.md'
    marker.touch()
    raw = tmp_path / 'raw'
    raw.mkdir()
    output = tmp_path / 'output'
    for key, value in dict(RAIL_MODEL_PROFILE='scripted', RAIL_RUNTIME_IMAGE='synthetic:test',
                           RAIL_EXTERNAL_DRIVE_MARKER=str(marker), RAIL_RAW_ROOT=str(raw),
                           RAIL_OUTPUT_ROOT=str(output)).items():
        monkeypatch.setenv(key, value)
    loaded = dict(workspace_id=str(uuid4()), actor_id=str(uuid4()), counts={})

    # Only external startup effects are replaced; start writes the real record.
    monkeypatch.setattr(bootstrap, 'local_environment', lambda env: env | {
        'RAIL_MIGRATOR_DATABASE_URL': 'postgresql://synthetic.invalid/test'})
    monkeypatch.setattr(bootstrap, 'provision', lambda env: None)
    class Database:
        def execute(self, *args):
            return SimpleNamespace(fetchone=lambda: (str(uuid4()),))
    monkeypatch.setattr(bootstrap.psycopg, 'connect', lambda *a, **kw: nullcontext(Database()))
    commands = []
    def run(command, **kwargs):
        commands.append(command)
        if command[-2:] == ['bootstrap', 'load']:
            Path(kwargs['env']['RAIL_DEMO_RESULT']).write_text(json.dumps(loaded))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(bootstrap.subprocess, 'run', run)
    bootstrap.start(ROOT)

    record = json.loads((output / 'checkpoint/stream/scripted-qualification.json').read_text())
    gateway = Gateway(None, None, load_settings(), scripted_profile(),
                      workspace_id=loaded['workspace_id'], source_id=str(uuid4()))
    monkeypatch.setattr(gateway, '_store', lambda *a, **kw: 'a' * 64)
    gateway.install_qualification(record, {'kind': 'agent', 'agent_run_id': str(uuid4())})
    assert gateway.routing_qualified, 'Real scripted startup must admit the forced route'
    assert gateway.planning_qualified, 'The scripted statistics executor must remain eligible'
    assert gateway.summary_qualified, 'The scripted final narrator must use its qualified schema'
    assert record['measurements'] == []
    assert 'SYNTHETIC' in record['limitation']
    assert any('--force-recreate' in command for command in commands)


def test_live_startup_qualifies_every_model_capability_active_skills_require():
    # A hosted or course start must qualify what routing eligibility checks;
    # otherwise statistics silently drops out of the router's choices.
    from railway_engine.models.composition import PLANNING_CRITICAL
    checks = set(getattr(bootstrap, 'LIVE_QUALIFICATION_CHECKS', ()))
    assert set(PLANNING_CRITICAL) <= checks
    assert 'forced_summary' in checks
    probe_for = {'forced_plan': 'forced_plan', 'named_tools': 'named_tool_choice'}
    root = Path(bootstrap.__file__).resolve().parents[4]
    for manifest in sorted((root / 'config/skills').glob('*/skill.yaml')):
        skill = json.loads(manifest.read_text())
        if skill.get('status') != 'active':
            continue
        for need in skill['requires']['model']:
            assert probe_for[need] in checks, (manifest.parent.name, need)
