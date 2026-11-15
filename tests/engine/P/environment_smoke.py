"""Opt-in Docker acceptance. Only b-env and rail-shared-benv are mutable fixtures."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from datetime import timedelta
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from infra.containers import environment as env, image_sets, lane_cleanup, test_databases

SHARED = 'rail-shared-benv'
PORT = 55461
BASE_IMAGE = 'pgvector/pgvector:0.8.2-pg18-bookworm@sha256:42e7f6b4e1eceb02ff14e3e6bc6108bbe259abbe83879dc1845d0da1ddeb555d'


def save(output, name, value):
    (output / name).write_text(json.dumps(value, sort_keys=True, indent=2) + '\n')


def public_inventory(project):
    result = {'containers': env.docker('ps', '-a', '--filter', 'label=com.docker.compose.project=' + project,
                                      '--format', '{{.ID}} {{.Names}} {{.State}}').splitlines(),
            'volumes': env.docker('volume', 'ls', '--filter', 'label=com.docker.compose.project=' + project,
                                 '--format', '{{.Name}}').splitlines(),
            'networks': env.docker('network', 'ls', '--filter', 'label=com.docker.compose.project=' + project,
                                  '--format', '{{.ID}} {{.Name}} {{.Labels}}').splitlines(),
            'images': env.docker('image', 'ls', '--filter', 'label=io.railway.lane=' + project,
                                '--format', '{{.Repository}}:{{.Tag}} {{.ID}}').splitlines()}
    for key in result:
        result[key].sort()
    result['networks'] = sorted(' '.join(line.split(' ', 2)[:2]) + ' ' +
                                ','.join(sorted(line.split(' ', 2)[2].split(',')))
                                for line in result['networks'])
    return result


def capture_cleanup(project, dry_run, output, filename):
    stream = io.StringIO()
    with redirect_stdout(stream):
        rows = lane_cleanup.cleanup(project, dry_run=dry_run)
    (output / filename).write_text(stream.getvalue() + json.dumps(rows, sort_keys=True) + '\n')
    return rows


def cleanup_case(project, output):
    if env.project_containers(project):
        raise env.Refused('cleanup fixture needs an empty b-env project')
    initial_images = set(env.docker('image', 'ls', '-q', '--no-trunc').split())
    token = uuid4().hex[:10]
    digest = hashlib.sha256(token.encode()).hexdigest()
    tag = f'{project}-fixture:inputs-{digest}'
    sentinel_tag = f'{project}-fixture-sentinel:{token}'
    network = f'{project}-fixture-{token}'
    volume = network
    foreign = container = None
    scratch = Path.home() / '.cache/agents/railway-env/b-env' / token
    scratch.mkdir(parents=True)
    (scratch / 'raw').mkdir()
    raw = scratch / 'raw/evidence.txt'
    raw.write_text('synthetic bind fixture; preserve')
    (scratch / 'Dockerfile').write_text(f'FROM {BASE_IMAGE}\n')
    tags = {**env.labels('lane', project), 'com.docker.compose.project': project}
    label_args = [part for k, v in tags.items() for part in ('--label', f'{k}={v}')]
    try:
        env.run(['docker', 'build', '--tag', tag, *label_args, str(scratch)], timeout=120)
        env.docker('image', 'tag', tag, sentinel_tag)
        env.docker('volume', 'create', *label_args, volume)
        env.docker('network', 'create', *label_args, network)
        container = env.docker('run', '-d', '--network', network, *label_args,
                               '--mount', f'type=volume,source={volume},target=/fixture-volume',
                               '--mount', f'type=bind,source={raw.parent},target=/fixture-raw',
                               '--entrypoint', 'sleep', tag, '600')
        # The foreign fixture intentionally lacks lane labels and must protect its volume/network.
        foreign = env.docker('create', '--network', network,
                             '--mount', f'type=volume,source={volume},target=/foreign',
                             '--entrypoint', 'sleep', BASE_IMAGE, '600')
        before = public_inventory(project)
        save(output, 'cleanup-before.json', before)
        dry = capture_cleanup(project, True, output, 'cleanup-dry-run.txt')
        after_dry = public_inventory(project)
        save(output, 'cleanup-after-dry.json', after_dry)
        assert after_dry == before
        assert any(r['action'] == 'refused' and r['kind'] == 'volume' for r in dry)
        env.docker('container', 'rm', foreign)
        foreign = None
        rows = capture_cleanup(project, False, output, 'cleanup-real.txt')
        assert sum(r['action'] == 'removed' for r in rows) == 4, rows
        repeated = capture_cleanup(project, False, output, 'cleanup-repeat.txt')
        assert all(r['action'] == 'kept' for r in repeated), repeated
        assert raw.read_text() == 'synthetic bind fixture; preserve'
        assert env.docker('image', 'inspect', '--format', '{{.Id}}', sentinel_tag)
        assert initial_images <= set(env.docker('image', 'ls', '-q', '--no-trunc').split())
        after = public_inventory(project)
        save(output, 'cleanup-after.json', after)
        assert not after['containers'] and not after['volumes'] and not after['networks']
        return {'case': 'cleanup', 'passed': True, 'removed': 4, 'dry_run_unchanged': True,
                'bind_unchanged': True, 'shared_images_preserved': True}
    finally:
        # Exact fixture IDs only; never touch any resource discovered by a name prefix.
        for identifier in (foreign, container):
            if identifier:
                try:
                    env.docker('container', 'rm', '-f', identifier)
                except env.OperationError:
                    pass
        for kind, identifier in (('network', network), ('volume', volume), ('image', tag), ('image', sentinel_tag)):
            try:
                env.docker(kind, 'rm', identifier)
            except env.OperationError:
                pass
        raw.unlink(missing_ok=True)
        (scratch / 'raw').rmdir()
        (scratch / 'Dockerfile').unlink()
        scratch.rmdir()


def fixture_environment():
    return {**os.environ, 'RAIL_SHARED_PROJECT': SHARED, 'RAIL_SHARED_PORT': str(PORT),
            'RAIL_TEST_DATABASE_URL': f'postgresql://postgres@127.0.0.1:{PORT}/postgres'}


def reaper_case(project, output):
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    env.shared_container(SHARED, PORT)
    base = fixture_environment()['RAIL_TEST_DATABASE_URL']
    names = ['rail_test_' + uuid4().hex for _ in range(4)]
    old, young, unmarked, leased = names
    logs = []
    def invoke(name, dry=False, *, role=None):
        command = [str(ROOT / 'scripts/reap-test-dbs'), '--older-than-hours', '1', '--database', name]
        if dry:
            command.append('--dry-run')
        config = fixture_environment()
        if role:
            config['RAIL_TEST_DATABASE_URL'] = make_conninfo(base, user=role)
        result = subprocess.run(command, env=config, capture_output=True, text=True, timeout=30)
        logs.append({'command': ' '.join(command), 'exit': result.returncode, 'stdout': result.stdout.strip()})
        return result.returncode, json.loads(result.stdout)
    with psycopg.connect(base, autocommit=True) as admin:
        try:
            now = admin.execute('SELECT clock_timestamp()').fetchone()[0]
            for name in names:
                admin.execute(sql.SQL('CREATE DATABASE {}').format(sql.Identifier(name)))
                if name == unmarked:
                    continue
                marker = {'schema': 'rail-test-db/1', 'run_id': str(__import__('uuid').UUID(name[10:])),
                          'created_at': (now - timedelta(hours=3 if name != young else 0)).isoformat(), 'lane': project}
                admin.execute(sql.SQL('COMMENT ON DATABASE {} IS {}').format(sql.Identifier(name), sql.Literal(json.dumps(marker))))
            assert invoke(old, True)[1][0]['action'] == 'would_remove'
            with psycopg.connect(make_conninfo(base, dbname=old)) as protected:
                assert invoke(old)[0] == 2
                assert protected.execute('SELECT 42').fetchone()[0] == 42
                assert invoke(young)[1][0]['action'] == 'kept'
                assert invoke(unmarked)[1][0]['action'] == 'kept'
                with test_databases.advisory(admin, 'rail-env:db:' + leased, wait=True):
                    assert invoke(leased)[0] == 2
                # Stop refuses even if the target database is not the maintenance database.
                try:
                    env.shared('stop', project=SHARED, port=PORT)
                except env.Refused:
                    logs.append({'case': 'stop-active', 'result': 'refused'})
                else:
                    raise AssertionError('shared stop interrupted an active test')
                assert protected.execute('SELECT 43').fetchone()[0] == 43
            assert invoke(old)[1][0]['action'] == 'removed'
            assert invoke(old)[1][0]['action'] == 'absent'
            assert invoke(leased)[1][0]['action'] == 'removed'
            assert invoke(young, role='wrong_role')[0] == 2
        finally:
            for name in names:
                admin.execute(sql.SQL('DROP DATABASE IF EXISTS {}').format(sql.Identifier(name)))
            save(output, 'reaper.json', logs)
            (output / 'reaper.txt').write_text('\n'.join(json.dumps(row, sort_keys=True) for row in logs) + '\n')
    return {'case': 'reaper', 'passed': True, 'cases': len(logs)}


def failures_case(project, output):
    logs = []
    missing = image_sets.inspect_image(f'{project}-absent:inputs-' + '0'*64)
    assert missing is None
    logs.append('missing image detected without assuming provenance')
    try:
        env.run([sys.executable, '-c', 'import time; time.sleep(60)'], timeout=.1)
    except env.OperationError:
        logs.append('timeout killed and reaped child')
    else:
        raise AssertionError('timeout not enforced')
    with ThreadPoolExecutor(2) as pool:
        rows = list(pool.map(lambda _: env.shared('status', project=SHARED, port=PORT), range(2)))
    assert all(row[0]['reason'] == 'healthy' for row in rows)
    logs.append('concurrent shared status serialized successfully')
    base = fixture_environment()
    base['RAIL_TEST_DATABASE_URL'] = f'postgresql://wrong_role@127.0.0.1:{PORT}/postgres'
    result = subprocess.run([str(ROOT / 'scripts/reap-test-dbs'), '--older-than-hours', '1', '--dry-run'],
                            env=base, capture_output=True, text=True, timeout=30)
    assert result.returncode == 2 and 'postgresql://' not in result.stdout
    logs.append('wrong role refused before database connection')
    save(output, 'failures.json', logs)
    return {'case': 'failures', 'passed': True, 'checks': logs}


def lifecycle(output):
    import psycopg
    first = env.shared('up', project=SHARED, port=PORT)
    second = env.shared('up', project=SHARED, port=PORT)
    assert first[0]['container'] == second[0]['container']
    assert first[0]['volumes'] == second[0]['volumes']
    base = fixture_environment()['RAIL_TEST_DATABASE_URL']
    with psycopg.connect(base, autocommit=True) as connection:
        connection.execute('CREATE TABLE IF NOT EXISTS public.benv_persistence (n int PRIMARY KEY)')
        connection.execute('INSERT INTO public.benv_persistence VALUES (42) ON CONFLICT DO NOTHING')
    env.shared('stop', project=SHARED, port=PORT)
    env.shared('stop', project=SHARED, port=PORT)
    restarted = env.shared('up', project=SHARED, port=PORT)
    assert restarted[0]['volumes'] == first[0]['volumes']
    with psycopg.connect(base, autocommit=True) as connection:
        assert connection.execute('SELECT n FROM public.benv_persistence').fetchone()[0] == 42
        connection.execute('DROP TABLE public.benv_persistence')
    save(output, 'shared-lifecycle.json', {'first': first, 'restart': restarted, 'persisted': 42})
    return {'case': 'shared-lifecycle', 'passed': True, 'volume_preserved': True}


def system_case(project, output):
    results = [lifecycle(output), reaper_case(project, output), failures_case(project, output)]
    manifest = output / 'images.json'
    config = {**os.environ, 'RAIL_IMAGES_MANIFEST': str(manifest), 'RAIL_POSTGRES_PORT': '55458', 'RAIL_WEB_PORT': '3458'}
    try:
        required = ('RAIL_POSTGRES_PASSWORD', 'RAIL_MIGRATOR_DATABASE_URL', 'RAIL_JOB_DATABASE_URL',
                    'RAIL_EVIDENCE_DATABASE_URL', 'RAIL_WORKSPACE_DATABASE_URL', 'RAIL_API_DATABASE_URL',
                    'RAIL_ADMIN_RO_DATABASE_URL', 'RAIL_JOB_BACKEND')
        if not all(config.get(key) for key in required):
            gated = subprocess.run([str(ROOT / 'scripts/dev'), '--lane', project], env=config,
                                   capture_output=True, text=True, timeout=60)
            (output / 'system-dev.txt').write_text(gated.stdout + gated.stderr)
            raise env.Refused('owner runtime configuration missing')
        image_sets.build_manifest(ROOT, shared=True, lane=None, revision='HEAD', output=manifest)
        started = subprocess.run([str(ROOT / 'scripts/dev'), '--lane', project], env=config,
                                 capture_output=True, text=True, timeout=1200)
        # Launcher failures are sanitized; no resolved Compose configuration is captured.
        (output / 'system-dev.txt').write_text(started.stdout + started.stderr)
        if started.returncode:
            raise env.OperationError('full stack did not start; see system-dev.txt')
        services = env.project_containers(project)
        save(output, 'services.json', services)
        refs = json.loads(manifest.read_text())['images']
        expected = {entry['id'] for entry in refs.values()}
        actual = {c['image'] for c in services}
        assert expected <= actual
        applications = [c for c in services if c['labels'].get('com.docker.compose.service') not in {'migrate', 'extension-probe'}]
        assert len(applications) == 16
        assert all(c['status'] == 'running' and c['health'] == 'healthy' for c in applications)
        results.append({'case': 'full-stack-images', 'passed': True})
        # Stop/start the lane database without deleting volumes; verify it survives.
        command = env.compose(project, 'system')
        env.run([*command, 'stop', 'database'], env=config, timeout=30)
        env.run([*command, 'up', '--no-build', '--pull', 'never', '--wait', 'database'], env=config, timeout=150)
        lane_cleanup.cleanup(project, dry_run=False)
    except (env.OperationError, env.Refused, AssertionError):
        results.append({'case': 'full-stack-images', 'passed': False, 'reason': 'image build, startup or identity check failed; see system-dev.txt/build evidence'})
    finally:
        if env.project_containers(project):
            lane_cleanup.cleanup(project, dry_run=False)
    # Infrastructure cases remain useful even when another owner's runtime is unavailable.
    results.append(cleanup_case(project, output))
    save(output, 'system.json', results)
    return {'case': 'system', 'passed': all(r['passed'] for r in results), 'results': results}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--case', choices=['cleanup', 'reaper', 'failures', 'system'], required=True)
    parser.add_argument('--project', default='b-env', choices=['b-env'])
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    result = {'case': args.case, 'passed': False}
    try:
        result = {'cleanup': cleanup_case, 'reaper': reaper_case, 'failures': failures_case,
                  'system': system_case}[args.case](args.project, args.output)
    finally:
        result.update(elapsed_s=round(time.monotonic()-started, 3),
                      revision=env.run(['git', 'rev-parse', 'HEAD'], cwd=ROOT))
        save(args.output, args.case + '-result.json', result)
        print(json.dumps(result, sort_keys=True))
    return 0 if result['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
