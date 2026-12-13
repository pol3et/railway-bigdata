"""Cleanup ownership, race checks and bounded command execution."""
from concurrent.futures import ThreadPoolExecutor
import copy
import importlib
import os
from pathlib import Path
import signal
import sys
import time

import pytest

from infra.containers import environment as env
ROOT = Path(__file__).resolve().parents[3]


def cleanup_module():
    assert (ROOT / 'infra/containers/lane_cleanup.py').is_file(), 'lane cleanup missing'
    return importlib.import_module('infra.containers.lane_cleanup')


def resource(kind, name, *, lane='b-env', **extra):
    return {'kind': kind, 'resource': name, 'id': name, 'labels': {
        'io.railway.repo': 'railway-bigdata', 'io.railway.lifecycle': 'lane',
        'io.railway.lane': lane, 'com.docker.compose.project': lane}, **extra}


class Resources:
    def __init__(self, rows):
        self.rows = {r['resource']: r for r in rows}
        self.removed = []
        self.fail = None
        self.race = None
        self.foreign = set()

    def inventory(self, lane):
        return copy.deepcopy(list(self.rows.values()))

    def inspect(self, row):
        current = copy.deepcopy(self.rows.get(row['resource']))
        if current and row['resource'] == self.race:
            current['id'] = 'replacement'
        return current

    def blockers(self, row, owned):
        return ['foreign-attachment'] if row['resource'] in self.foreign else []

    def remove(self, row):
        if row['resource'] == self.fail:
            raise env.OperationError('failure')
        self.removed.append(row['resource'])
        self.rows.pop(row['resource'])


@pytest.fixture
def store(monkeypatch):
    mod = cleanup_module()
    rows = [resource('container', 'container-a', mounts=[{'Type': 'bind', 'Source': '/raw'}]),
            resource('network', 'network-a'), resource('volume', 'volume-a'),
            resource('image', 'b-env-runtime:inputs-'+'a'*64)]
    fake = Resources(rows)
    monkeypatch.setattr(mod, 'inventory', fake.inventory)
    monkeypatch.setattr(mod, 'inspect_resource', fake.inspect)
    monkeypatch.setattr(mod, 'blockers', fake.blockers)
    monkeypatch.setattr(mod, 'remove_resource', fake.remove)
    return mod, fake


def test_dry_run_leaves_every_resource_and_bind_mount_untouched(store):
    mod, fake = store
    rows = mod.cleanup('b-env', dry_run=True)
    assert len(rows) == 4 and {r['action'] for r in rows} == {'would_remove'}
    assert fake.removed == [] and len(fake.rows) == 4


def test_cleanup_exact_ownership_and_idempotence(store):
    mod, fake = store
    for row in (resource('volume', 'b-env-other', lane='b-env-other'),
                resource('volume', 'unlabelled'), resource('image', 'railway-engine-runtime:git-'+'b'*40)):
        if row['resource'] == 'unlabelled':
            row['labels'] = {}
        fake.rows[row['resource']] = row
    first = mod.cleanup('b-env', dry_run=False)
    assert len([r for r in first if r['action'] == 'removed']) == 4
    assert set(fake.rows) == {'b-env-other', 'unlabelled', 'railway-engine-runtime:git-'+'b'*40}
    assert all(r['action'] == 'kept' for r in mod.cleanup('b-env', dry_run=False))


def test_foreign_volume_attachment_is_retained(store):
    mod, fake = store
    fake.foreign.add('volume-a')
    rows = mod.cleanup('b-env', dry_run=False)
    assert next(r for r in rows if r['resource'] == 'volume-a')['action'] == 'refused'
    assert 'volume-a' in fake.rows


def test_resource_identity_race_refuses(store):
    mod, fake = store
    fake.race = 'volume-a'
    rows = mod.cleanup('b-env', dry_run=False)
    assert next(r for r in rows if r['resource'] == 'volume-a')['action'] == 'refused'
    assert 'volume-a' in fake.rows


def test_partial_failure_can_be_retried_without_duplicate_removal(store):
    mod, fake = store
    fake.fail = 'volume-a'
    assert any(r['action'] == 'failed' for r in mod.cleanup('b-env', dry_run=False))
    fake.fail = None
    assert mod.cleanup('b-env', dry_run=False)[0]['action'] == 'removed'
    assert len(fake.removed) == len(set(fake.removed)) == 4


def test_two_cleaners_serialize(store):
    mod, fake = store
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(mod.cleanup, 'b-env', dry_run=False) for _ in range(2)]
        results = [f.result() for f in futures]
    assert len(fake.removed) == 4
    assert sum(r['action'] == 'removed' for result in results for r in result) == 4


def test_external_volumes_are_kept(store):
    mod, fake = store
    fake.rows['volume-a']['external'] = True
    rows = mod.cleanup('b-env', dry_run=False)
    assert next(r for r in rows if r['resource'] == 'volume-a')['action'] == 'kept'


def test_timeout_kills_child_before_lock_is_released(tmp_path):
    pidfile = tmp_path / 'pid'
    with env.lock('test-cancellation'):
        with pytest.raises(env.OperationError, match='timed out'):
            env.run([sys.executable, '-c',
                     'import os,time,pathlib; pathlib.Path(os.environ["PID_FILE"]).write_text(str(os.getpid())); time.sleep(60)'],
                    env={**os.environ, 'PID_FILE': str(pidfile)}, timeout=.2)
    with pytest.raises(ProcessLookupError):
        os.kill(int(pidfile.read_text()), 0)
    with env.lock('test-cancellation', timeout=.1):
        pass


def test_lock_timeout_is_bounded():
    with env.lock('test-contention'):
        with pytest.raises(env.OperationError, match='lock timed out'):
            with env.lock('test-contention', timeout=.05):
                pytest.fail('lock acquired twice')


def test_provider_error_does_not_echo_output():
    with pytest.raises(env.OperationError) as error:
        env.run([sys.executable, '-c', 'import sys; print("secret-canary"); sys.exit(1)'])
    assert 'secret-canary' not in str(error.value)


def test_interrupt_reaps_child_and_releases_lock(tmp_path):
    # A real SIGINT while the wrapper waits must never leave its child alive.
    import subprocess
    pidfile = tmp_path / 'interrupt-pid'
    script = '''import os,sys
from infra.containers.environment import lock,run
with lock('test-interrupt'):
    run([sys.executable,'-c','import os,time,pathlib; pathlib.Path(os.environ["PID_FILE"]).write_text(str(os.getpid())); time.sleep(60)'])
'''
    wrapper = subprocess.Popen([sys.executable, '-c', script], cwd=ROOT,
                               env={**os.environ, 'PID_FILE': str(pidfile)},
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        deadline = time.monotonic() + 5
        while not pidfile.exists() and time.monotonic() < deadline:
            time.sleep(.01)
        assert pidfile.exists()
        assert int(subprocess.check_output(
            ['ps', '-p', str(wrapper.pid), '-o', 'ppid='], text=True)) == os.getpid()
        wrapper.send_signal(signal.SIGINT)
        wrapper.communicate(timeout=5)
        with pytest.raises(ProcessLookupError):
            os.kill(int(pidfile.read_text()), 0)
        with env.lock('test-interrupt', timeout=.1):
            pass
    finally:
        if wrapper.poll() is None:
            assert int(subprocess.check_output(
                ['ps', '-p', str(wrapper.pid), '-o', 'ppid='], text=True)) == os.getpid()
            wrapper.kill()
            wrapper.communicate()
