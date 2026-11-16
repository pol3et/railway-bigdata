import importlib
import importlib.util
import json
import os
import time

import pytest


def component(name):
    path = 'railway_engine.jobs.' + name
    assert importlib.util.find_spec(path), f'missing jobs {name} component'
    return importlib.import_module(path)


def test_setup_repeat_is_immutable(jobs):
    bootstrap = component('bootstrap')
    first = bootstrap.setup(jobs)
    assert first == bootstrap.setup(jobs)
    assert {'acq.fetch@1', 'doc.parse_on_request@1', 'review.intake@1', 'doc.embed@1',
            'doc.claim_extract@1', 'acq.projects_parse@1', 'review.project_links@1'} <= set(first)
    with jobs.connection() as db:
        assert db.execute('SELECT count(*) AS n FROM ops.processor').fetchone()['n'] == len(first)


def test_health_idle_and_busy_and_dead(jobs, tmp_path, monkeypatch, login):
    marker=tmp_path/'README.md';marker.touch()
    raw=tmp_path/'raw';raw.mkdir()
    monkeypatch.setenv('RAIL_RAW_ROOT',str(raw))
    monkeypatch.setenv('RAIL_EXTERNAL_DRIVE_MARKER',str(marker))
    monkeypatch.setenv('RAIL_ACQ_WORKER_DATABASE_URL',login('rail_worker_acq'))
    bootstrap = component('bootstrap')
    health = component('health')
    bootstrap.setup(jobs)
    stamp = tmp_path / 'health.json'
    health.write_stamp('worker', ['net'], stamp)
    result = health.check(jobs, stamp)
    assert result['status'] == 'ready'
    assert result['queues'] == ['net']
    assert result['capabilities']['paid_execution'] == 'held_unqualified'
    value = json.loads(stamp.read_text())
    value['updated_at'] = time.time() - 76
    stamp.write_text(json.dumps(value))
    assert health.check(jobs, stamp)['status'] == 'unhealthy'
    health.write_stamp('worker', ['net'], stamp)
    value = json.loads(stamp.read_text())
    value['pid'] = 99999999
    stamp.write_text(json.dumps(value))
    assert health.check(jobs, stamp)['status'] == 'unhealthy'


def test_health_missing_configuration_sanitized(monkeypatch, capsys):
    from railway_engine.jobs.__main__ import main
    monkeypatch.delenv('RAIL_JOB_DATABASE_URL', raising=False)
    try:
        status = main(['health'])
    except SystemExit as exc:
        status = exc.code
    assert status == 1
    result = json.loads(capsys.readouterr().out)
    assert result['status'] == 'unhealthy'


def test_health_database_deadline(tmp_path):
    from railway_engine.jobs import Jobs
    health = component('health')
    stamp = tmp_path / 'health.json'
    health.write_stamp('reaper', [], stamp)
    started = time.monotonic()
    result = health.check(Jobs('postgresql://do_not_print:secret@127.0.0.1:1/absent'), stamp)
    assert time.monotonic() - started < 3.5
    assert result['status'] == 'unhealthy'
    assert 'secret' not in json.dumps(result)


def test_storage_explicit_mount_marker(monkeypatch, tmp_path):
    from railway_engine.storage import Storage
    marker = tmp_path / 'README.md'
    marker.touch()
    root = tmp_path / 'raw'
    root.mkdir()
    monkeypatch.setenv('RAIL_EXTERNAL_DRIVE_MARKER', str(marker))
    assert Storage(root, None).marker == marker
    marker.unlink()
    from railway_engine.storage.store import MountUnavailable
    with pytest.raises(MountUnavailable):
        Storage(root, None)


def test_compose_consumers_cover_owner_manifests():
    import yaml
    from conftest import ROOT
    from railway_engine.jobs.bootstrap import manifests
    document = yaml.safe_load((ROOT / 'compose.yaml').read_text())
    queues = set()
    for name, service in document['services'].items():
        if name.startswith('worker-'):
            command = service['command']
            for flag in ('--queues','--queue'):
                if flag in command:
                    tail = command[command.index(flag)+1:]
                    queues.update(tail[:next((i for i,v in enumerate(tail) if v.startswith('--')), len(tail))])
    assert {m['queue_key'] for m in manifests()} <= queues
    assert document['services']['worker-net-express']['command'][-2:] == ['--min-priority','100']
    assert document['services']['jobs-setup']['healthcheck']['disable'] is True


def test_cli_fetch_is_registered_link_only(monkeypatch, capsys):
    from railway_engine.jobs.__main__ import main
    with pytest.raises(SystemExit) as e:
        main(['fetch','--help'])
    output = capsys.readouterr().out
    assert e.value.code == 0 and '--link' in output and '--url' not in output


def test_setup_registers_seed_link_without_fetching(jobs):
    component('bootstrap').setup(jobs)
    with jobs.connection() as db:
        row=db.execute("SELECT locator FROM acq.link_ref WHERE locator->>'seed_id'='koralm-grant-fiche'").fetchone()
        assert row is not None
        assert db.execute('SELECT count(*) AS n FROM raw.fetch').fetchone()['n']==0


def test_health_refuses_missing_worker_mount(jobs, tmp_path, monkeypatch):
    component('bootstrap').setup(jobs)
    health=component('health'); stamp=tmp_path/'stamp.json'
    health.write_stamp('worker',['net'],stamp)
    monkeypatch.setenv('RAIL_RAW_ROOT',str(tmp_path/'missing'))
    monkeypatch.setenv('RAIL_EXTERNAL_DRIVE_MARKER',str(tmp_path/'missing-marker'))
    assert health.check(jobs,stamp)['status']=='unhealthy'


def test_configuration_drift_refuses_re_registration(jobs, monkeypatch, tmp_path):
    import psycopg
    bootstrap=component('bootstrap');bootstrap.setup(jobs)
    changed=bootstrap.config('parse');changed['policy']['deadline_s']+=1
    path=tmp_path/'parse.json';path.write_text(json.dumps(changed))
    monkeypatch.setenv('RAIL_PARSE_CONFIG',str(path))
    with pytest.raises(psycopg.Error,match='already registered'):
        bootstrap.setup(jobs)
