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
            'doc.claim_extract@1', 'acq.projects_parse@1'} <= set(first)
    with jobs.connection() as db:
        assert db.execute('SELECT count(*) AS n FROM ops.processor').fetchone()['n'] == len(first)


def test_health_idle_and_busy_and_dead(jobs, tmp_path):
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
