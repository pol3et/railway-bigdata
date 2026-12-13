"""Configuration boundaries: execute Compose, never inspect resolved credentials."""
import importlib
from datetime import UTC, datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
from uuid import uuid4

import pytest

ROOT = Path(__file__).resolve().parents[3]


def environment():
    assert (ROOT / 'infra/containers/environment.py').is_file(), 'environment commands missing'
    return importlib.import_module('infra.containers.environment')


def configuration(path='compose.yaml', **overrides):
    # Deliberately discard the caller environment: resolved JSON must contain no credentials.
    env = {'PATH': os.environ['PATH'], 'HOME': os.environ['HOME'], **overrides}
    p = subprocess.run(['docker', 'compose', '--env-file', os.devnull, '-f', str(ROOT / path),
                        '--profile', '*', 'config', '--format', 'json'],
                       env=env, capture_output=True, text=True, timeout=30)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


def test_shared_profile_selects_only_database_and_uses_canonical_definition():
    config = configuration()
    assert {k for k, v in config['services'].items() if 'shared' in v.get('profiles', [])} == {'database'}
    assert all('system' in v['profiles'] for v in config['services'].values())
    db = config['services']['database']
    assert db['environment']['POSTGRES_HOST_AUTH_METHOD'] == 'scram-sha-256'
    assert db['ports'][0]['published'] == '55411'


def test_legacy_adapter_replaces_ports_and_profiles():
    config = configuration('infra/containers/compose.test.yaml', RAIL_TEST_POSTGRES_PORT='55430')
    db = config['services']['db']
    assert len(db['ports']) == 1
    assert db['ports'][0]['published'] == '55430'
    assert not db.get('profiles')
    assert db['environment']['POSTGRES_USER'] == 'postgres'
    assert db['environment']['POSTGRES_DB'] == 'postgres'
    assert db['environment']['POSTGRES_HOST_AUTH_METHOD'] == 'trust'
    assert db['volumes'][0]['source'] == 'test_database'


def test_ad_inheritance_keeps_its_database_and_admin():
    config = configuration('db/tests/AD/compose.yaml', RAIL_AD_TEST_DATABASE='fixture')
    assert config['services']['admin']['depends_on']['db']['condition'] == 'service_healthy'
    assert len(config['services']['db']['ports']) == 1


def test_shared_override_is_explicit_and_paired():
    mod = environment()
    assert mod.shared_target(None, None) == ('rail-shared', 55430)
    assert mod.shared_target('rail-shared-benv', 55461) == ('rail-shared-benv', 55461)
    for project, port in [('rail-shared', 55461), ('b-env', 55461), ('rail-shared-benv', 55430)]:
        with pytest.raises(ValueError):
            mod.shared_target(project, port)


def test_shared_settings_do_not_change_parent_environment(monkeypatch):
    mod = environment()
    monkeypatch.setenv('RAIL_POSTGRES_USER', 'rail_migrator')
    env = mod.shared_environment('rail-shared-benv', 55461)
    assert os.environ['RAIL_POSTGRES_USER'] == 'rail_migrator'
    assert env['RAIL_POSTGRES_USER'] == env['RAIL_POSTGRES_DB'] == 'postgres'
    assert env['RAIL_POSTGRES_PORT'] == '55461'
    assert env['RAIL_LIFECYCLE'] == 'shared'


@pytest.mark.parametrize('lane', ['', '../b-env', 'B', 'b env', 'x'*49, 'rail-shared', 'rail-shared-benv', 'railway-engine', 'eng-int'])
def test_protected_and_hostile_lane_names_refuse(lane):
    with pytest.raises(ValueError):
        environment().validate_lane(lane)


def test_cli_error_is_sanitized(monkeypatch, capsys):
    mod = environment()
    def unavailable(*a, **kw):
        raise RuntimeError('credential-canary-do-not-display')
    monkeypatch.setattr(mod, 'shared', unavailable)
    assert mod.main(['shared', 'status']) == 1
    assert 'credential-canary' not in capsys.readouterr().out


def test_system_rejects_trust_before_docker(tmp_path, monkeypatch):
    from test_platform import configure_dev
    ops = configure_dev(tmp_path, monkeypatch)
    monkeypatch.setenv('RAIL_POSTGRES_HOST_AUTH_METHOD', 'trust')
    with pytest.raises(ValueError, match='trust'):
        ops.full_dev()


def test_dev_selects_images_once_and_never_implicitly_builds(tmp_path, monkeypatch):
    from test_platform import configure_dev
    ops = configure_dev(tmp_path, monkeypatch)
    calls = []
    resolutions = []
    def resolve(root, manifest, lane):
        resolutions.append((root, manifest, lane))
        return {'RAIL_RUNTIME_IMAGE': 'shared-runtime:verified',
                'RAIL_DOCUMENT_IMAGE': 'shared-document:verified', 'RAIL_WEB_IMAGE': 'shared-web:verified'}
    def execute(command, **kwargs):
        calls.append((command, kwargs))
        return '{"vector":"pass"}'
    monkeypatch.setattr(ops, 'resolve_images', resolve, raising=False)
    monkeypatch.setattr(ops, 'run', execute, raising=False)
    ops.full_dev(lane='b-env')
    assert len(resolutions) == 1 and resolutions[0][2] == 'b-env'
    assert len(calls) == 5
    assert calls[3][0][-1] == "jobs-setup"
    assert "--wait" not in calls[3][0]
    for command, kwargs in calls:
        assert '--build' not in command
        assert command[command.index('-p')+1] == 'b-env'
        assert kwargs['env']['RAIL_RUNTIME_IMAGE'] == 'shared-runtime:verified'
        assert kwargs['env']['RAIL_LIFECYCLE'] == 'lane'
        assert kwargs['timeout'] > 0


def test_shared_up_can_fetch_missing_pinned_base_without_building(monkeypatch):
    mod = environment()
    calls = []
    monkeypatch.setattr(mod, 'project_containers', lambda _: [])
    monkeypatch.setattr(mod, 'run', lambda command, **kw: calls.append(command))
    monkeypatch.setattr(mod, 'shared_container', lambda *a, **kw: {'id': 'fixture', 'mounts': []})
    mod.shared('up', project='rail-shared-benv', port=55461)
    assert len(calls) == 1
    assert calls[0][-1] == 'database'
    assert '--no-build' in calls[0]
    assert calls[0][calls[0].index('--pull')+1] == 'missing'


def test_shared_up_refuses_legacy_cutover_without_mutation(monkeypatch):
    mod = environment()
    monkeypatch.setattr(mod, 'project_containers', lambda _: [{'labels': {'com.docker.compose.service': 'db'}}])
    def unexpected(*args, **kwargs):
        pytest.fail('legacy server must not be changed')
    monkeypatch.setattr(mod, 'run', unexpected)
    with pytest.raises(ValueError, match='cutover'):
        mod.shared('up', project='rail-shared', port=55430)


def test_inspect_container_without_healthcheck():
    mod = environment()
    base = configuration()['services']['database']['image']
    project = mod.validate_lane(os.environ.get('COMPOSE_PROJECT_NAME', 'b-env'))
    if project == 'b-demo':
        raise ValueError('protected demo project')
    name = project + '-no-health-' + uuid4().hex[:12]
    fixture_labels = {
        'railway.fixture.lane': os.environ.get('RAIL_FIXTURE_LANE', project),
        'railway.fixture.attempt': os.environ.get('RAIL_FIXTURE_ATTEMPT', 'manual'),
        'railway.fixture.scope': 'fixture',
        'railway.fixture.expires-at': os.environ.get('RAIL_FIXTURE_EXPIRES_AT',
            (datetime.now(UTC) + timedelta(days=1)).strftime('%Y-%m-%dT%H:%M:%SZ')),
    }
    fixture_args = [arg for key, value in fixture_labels.items()
                    for arg in ('--label', key + '=' + value)]
    identifier = mod.docker('create', '--pull', 'never', '--name', name,
                            '--label', 'com.docker.compose.project=' + project,
                            '--label', 'io.railway.lane=' + project,
                            *fixture_args,
                            '--entrypoint', 'sleep', base, '60')
    try:
        result = mod.inspect_container(identifier)
        assert result['health'] is None
        assert result['status'] == 'created'
        assert all(result['labels'][key] == value for key, value in fixture_labels.items())
        assert 'Env' not in result
    finally:
        mod.docker('container', 'rm', name)


def test_script_refusal_uses_exit_two_without_credentials():
    result = subprocess.run([str(ROOT / 'scripts/reap-test-dbs'), '--older-than-hours', '0', '--dry-run'],
                            capture_output=True, text=True, timeout=30)
    assert result.returncode == 2
    assert json.loads(result.stdout)['action'] == 'refused'


@pytest.mark.parametrize('port', [0, -1, 'not-a-port'])
def test_invalid_shared_port_refuses_instead_of_defaulting(port):
    with pytest.raises(ValueError):
        environment().shared_target('rail-shared', port)


def test_default_dev_preserves_browser_bootstrap_and_scopes_lane(tmp_path, monkeypatch):
    from test_platform import platform
    from railway_engine.api.stream import bootstrap
    ops = platform()
    seen = []
    previous = os.environ.get('COMPOSE_PROJECT_NAME')
    monkeypatch.setattr(bootstrap, 'start', lambda root: seen.append((root, {
        key: os.environ.get(key) for key in ('COMPOSE_PROJECT_NAME', 'RAIL_LIFECYCLE', 'RAIL_LANE',
                                            'RAIL_HOSTED_ENV_FILE')})))
    monkeypatch.setenv('RAIL_HOSTED_ENV_FILE', '/synthetic/owner.env')
    ops.dev(lane='b-env')
    assert seen == [(ROOT, {'COMPOSE_PROJECT_NAME': 'b-env', 'RAIL_LIFECYCLE': 'lane',
                           'RAIL_LANE': 'b-env', 'RAIL_HOSTED_ENV_FILE': '/synthetic/owner.env'})]
    assert os.environ.get('COMPOSE_PROJECT_NAME') == previous
