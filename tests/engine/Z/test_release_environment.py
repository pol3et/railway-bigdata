"""Release environment boundaries, independent of paid services."""
import importlib
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / 'tests/integration/checkpoint'))
sys.path.insert(0, str(ROOT))


@pytest.fixture
def driver(monkeypatch):
    module = importlib.import_module('release')
    monkeypatch.setattr(module, 'PROJECT', 'b-release')
    monkeypatch.setattr(module, 'BUDGET_PATH', module.BUDGET_PATH)
    return module


def test_assigned_project_survives_filtered_child_environment(driver, tmp_path, monkeypatch):
    binary = tmp_path / 'actual-docker'
    binary.write_text('#!/bin/sh\nexit 0\n')
    binary.chmod(0o700)
    monkeypatch.setattr(driver.shutil, 'which', lambda _: str(binary))
    monkeypatch.setattr(Path, 'home', classmethod(lambda cls: tmp_path))
    driver.configure_project('b-release-fix')
    monkeypatch.setenv('RAIL_POSTGRES_PORT', '55507')
    monkeypatch.setenv('RAIL_WEB_PORT', '3507')
    env = driver.test_environment()
    assert env['RAIL_TEST_LANE'] == env['COMPOSE_PROJECT_NAME'] == 'b-release-fix'
    assert env['RAIL_POSTGRES_PORT'] == '55507' and env['RAIL_WEB_PORT'] == '3507'
    assert 'RAIL_TEST_POSTGRES_PORT' not in env
    assert str(driver.ROOT / 'src') in env['PYTHONPATH'].split(os.pathsep)
    wrapper = Path(env['PATH'].split(os.pathsep)[0])
    assert 'b-release-fix' in wrapper.parts
    clean = {k: v for k, v in env.items() if not k.startswith(('RAIL_', 'COMPOSE_'))}
    for project, expected in [('b-release-fix', 0), ('b-release', 2), ('b-demo', 2)]:
        result = subprocess.run(['docker', 'create', '--label',
            'com.docker.compose.project=' + project, 'fixture'], env=clean, capture_output=True)
        assert result.returncode == expected


@pytest.mark.parametrize('project', ['b-demo', 'rail-shared', 'eng-int', '../escape', ''])
def test_protected_projects_cannot_become_release_owners(driver, project):
    with pytest.raises(ValueError):
        driver.configure_project(project)


def test_offline_all_never_enters_live_start(driver, tmp_path, monkeypatch):
    from contextlib import nullcontext
    monkeypatch.setattr(driver, 'project_lock', lambda *a: nullcontext())
    monkeypatch.setattr(driver, 'manifest_for', lambda *a: {'preflight_errors': []})
    monkeypatch.setattr(driver, 'verify_checkout', lambda *a: 'a' * 40)
    monkeypatch.setattr(driver, 'run_checks', lambda *a: [])
    monkeypatch.setattr(driver, 'smoke', lambda name, *a: {'id': name})
    monkeypatch.setattr(driver, 'make_receipt', lambda *a: {'demo_gate': 'blocked', 'counts': {}})
    monkeypatch.setattr(driver, 'write_receipt', lambda *a: None)
    monkeypatch.setenv('RAIL_HOSTED_ENV_FILE', '/synthetic/must-not-read.env')
    def forbidden(*a):
        pytest.fail('offline mode entered live_system')
    monkeypatch.setattr(driver, 'live_system', forbidden)
    assert driver.main(['all', '--offline', '--project', 'b-release-fix', '--head', 'a' * 40,
                        '--out', str(tmp_path), '--media', str(tmp_path / 'media')]) == 2
    system = json.loads((tmp_path / 'system.json').read_text())
    assert system['status'] == 'blocked' and system['paid_start_attempted'] is False
    assert 'offline' in system['reason']


def test_required_prerequisite_skips_cannot_pass(driver, tmp_path):
    script = tmp_path / 'test_prerequisite.py'
    script.write_text('import pytest\ndef test_present(): pass\n'
                      '@pytest.mark.skip(reason="required environment absent")\ndef test_missing(): pass\n')
    junit = tmp_path / 'result.xml'
    result = driver.run_command([sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider',
                                 str(script), '--junitxml=' + str(junit)], tmp_path,
                                tmp_path / 'output.txt', junit=junit, require_no_skips=True)
    assert result['status'] == 'blocked'
    assert result['required_skipped'] == 1
    assert result['not_run'][0]['reason'] == 'required environment absent'


def test_receipt_accepts_assigned_release_project(driver):
    from release_receipt import make_receipt
    result = make_receipt({'project': 'b-release-fix', 'schema_version': 1}, [], [])
    assert 'invalid manifest schema/project' not in result['problems']
    assert result['demo_gate'] == 'blocked'
