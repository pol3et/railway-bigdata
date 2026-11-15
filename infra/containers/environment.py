"""Bounded local environment commands; never load credential files or print child output."""
import argparse
from contextlib import contextmanager
import fcntl
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
REPO = 'railway-bigdata'
PREFIX = 'io.railway.'


class Refused(ValueError):
    """A safe, static refusal suitable for printing."""


class OperationError(RuntimeError):
    """A sanitized provider failure."""


def validate_lane(lane):
    if not isinstance(lane, str) or not re.fullmatch(r'[a-z][a-z0-9-]{0,47}', lane):
        raise Refused('invalid lane identifier')
    if lane in {'railway-engine', 'eng-int'} or lane.startswith('rail-shared'):
        raise Refused('protected project')
    return lane


def labels(lifecycle, lane=None):
    result = {PREFIX + 'repo': REPO, PREFIX + 'lifecycle': lifecycle}
    if lane is not None:
        result[PREFIX + 'lane'] = validate_lane(lane)
    return result


@contextmanager
def lock(name, *, timeout=30):
    if not re.fullmatch(r'[a-zA-Z0-9_.-]+', name):
        raise Refused('invalid lock name')
    folder = Path.home() / '.cache/agents/railway-env/locks'
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / (name + '.lock')).open('a') as handle:
        deadline = time.monotonic() + timeout
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise OperationError('environment lock timed out') from None
                time.sleep(min(.05, max(0, deadline - time.monotonic())))
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def run(command, *, env=None, cwd=None, timeout=30, input=None):
    """Kill and reap the process group before releasing any caller's lock."""
    try:
        process = subprocess.Popen(command, cwd=cwd, env=env, start_new_session=True,
                                   stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.PIPE, text=True)
    except OSError:
        raise OperationError('command unavailable') from None
    try:
        output, _ = process.communicate(input, timeout=timeout)
    except BaseException as exc:
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.communicate()
        if isinstance(exc, subprocess.TimeoutExpired):
            raise OperationError('command timed out') from None
        raise
    if process.returncode:
        raise OperationError('command failed; child output withheld')
    return output.strip()


def docker(*args):
    return run(['docker', *args])


def inspect_container(identifier):
    # Do not fetch Config.Env, command arguments, health logs, or other secrets.
    template = ('{"id":{{json .Id}},"name":{{json .Name}},"labels":{{json .Config.Labels}},'
                '"image":{{json .Image}},"mounts":{{json .Mounts}},'
                '"networks":{{json .NetworkSettings.Networks}},'
                '"ports":{{json .NetworkSettings.Ports}},"status":{{json .State.Status}},'
                '"health":{{with index .State "Health"}}{{json .Status}}{{else}}null{{end}}}')
    return json.loads(docker('container', 'inspect', '--format', template, identifier))


def project_containers(project):
    ids = docker('ps', '-aq', '--filter', f'label=com.docker.compose.project={project}').split()
    return [inspect_container(identifier) for identifier in ids]


def shared_target(project=None, port=None):
    project = os.environ.get('RAIL_SHARED_PROJECT', 'rail-shared') if project is None else project
    try:
        port = int(os.environ.get('RAIL_SHARED_PORT', '55430') if port is None else port)
    except (TypeError, ValueError):
        raise Refused('invalid shared port') from None
    if (project, port) not in {('rail-shared', 55430), ('rail-shared-benv', 55461)}:
        raise Refused('shared project and port must be an approved pair')
    return project, port


def shared_environment(project, port):
    return {**os.environ, 'COMPOSE_PROJECT_NAME': project, 'COMPOSE_PROFILES': 'shared',
            'RAIL_LIFECYCLE': 'shared', 'RAIL_LANE': '',
            'RAIL_POSTGRES_PORT': str(port), 'RAIL_POSTGRES_USER': 'postgres',
            'RAIL_POSTGRES_DB': 'postgres', 'RAIL_POSTGRES_PASSWORD': '',
            'RAIL_POSTGRES_HOST_AUTH_METHOD': 'trust'}


def compose(project, profile, root=ROOT):
    return ['docker', 'compose', '--env-file', os.devnull, '-f', str(root / 'compose.yaml'),
            '-p', project, '--profile', profile]


def shared_container(project, port, *, allow_legacy=False):
    candidates = [c for c in project_containers(project)
                  if (c['labels'] or {}).get('com.docker.compose.service') in {'database', 'db'}]
    if len(candidates) != 1:
        raise Refused('shared database identity missing or ambiguous')
    container = candidates[0]
    tag = container['labels'] or {}
    legacy = tag.get('com.docker.compose.service') == 'db'
    if legacy:
        if not allow_legacy or project != 'rail-shared':
            raise Refused('legacy shared instance requires orchestrator cutover')
    elif any(tag.get(k) != v for k, v in labels('shared').items()):
        raise Refused('shared database ownership does not match')
    bindings = (container['ports'] or {}).get('5432/tcp')
    if bindings != [{'HostIp': '127.0.0.1', 'HostPort': str(port)}]:
        raise Refused('shared database port does not match')
    if container['status'] != 'running' or container['health'] != 'healthy':
        raise Refused('shared database is not healthy')
    return container


def shared(action, *, project=None, port=None):
    project, port = shared_target(project, port)
    with lock('project-' + project):
        if action == 'up':
            current = project_containers(project)
            if any((c['labels'] or {}).get('com.docker.compose.service') == 'db' for c in current):
                raise Refused('legacy shared instance requires orchestrator cutover')
            if any(any((c['labels'] or {}).get(k) != v for k, v in labels('shared').items())
                   for c in current):
                raise Refused('foreign resource in shared project')
            run([*compose(project, 'shared'), 'up', '--no-build', '--pull', 'missing',
                 '--wait', '--wait-timeout', '120', 'database'],
                env=shared_environment(project, port), timeout=150)
        if action == 'stop':
            from infra.containers.test_databases import stop_shared
            return stop_shared(project, port)
        container = shared_container(project, port, allow_legacy=action == 'status')
        return [{'resource': project, 'action': 'kept', 'reason': 'healthy', 'port': port,
                 'container': container['id'],
                 'volumes': [m['Name'] for m in container['mounts'] if m['Type'] == 'volume']}]


def main(argv=None):
    parser = argparse.ArgumentParser(description='Shared services, verified images and bounded cleanup')
    sub = parser.add_subparsers(dest='command', required=True)
    service = sub.add_parser('shared')
    service.add_argument('action', choices=['up', 'status', 'stop'])
    service.add_argument('--project')
    service.add_argument('--port', type=int)
    images = sub.add_parser('images')
    images.add_argument('action', choices=['build'])
    group = images.add_mutually_exclusive_group(required=True)
    group.add_argument('--shared', action='store_true')
    group.add_argument('--lane')
    images.add_argument('--revision', default='HEAD')
    images.add_argument('--output', required=True, type=Path)
    cleanup = sub.add_parser('lane-clean')
    cleanup.add_argument('lane')
    cleanup.add_argument('--dry-run', action='store_true')
    reap = sub.add_parser('reap-test-dbs')
    reap.add_argument('--older-than-hours', type=float, required=True)
    reap.add_argument('--dry-run', action='store_true')
    reap.add_argument('--database')
    args = parser.parse_args(argv)
    try:
        if args.command == 'shared':
            rows = shared(args.action, project=args.project, port=args.port)
        elif args.command == 'images':
            from infra.containers.image_sets import build_manifest
            rows = build_manifest(ROOT, shared=args.shared, lane=args.lane,
                                  revision=args.revision, output=args.output)
        elif args.command == 'lane-clean':
            from infra.containers.lane_cleanup import cleanup
            rows = cleanup(args.lane, dry_run=args.dry_run)
        else:
            from infra.containers.test_databases import reap
            rows = reap(older_than_hours=args.older_than_hours, dry_run=args.dry_run,
                        database=args.database)
        print(json.dumps(rows, sort_keys=True))
        if isinstance(rows, list):
            if any(row['action'] == 'failed' for row in rows):
                return 1
            if any(row['action'] == 'refused' for row in rows):
                return 2
        return 0
    except Refused as exc:
        print(json.dumps({'action': 'refused', 'reason': str(exc)}))
        return 2
    except (Exception, KeyboardInterrupt):
        print(json.dumps({'action': 'failed', 'reason': 'environment operation failed or interrupted'}))
        return 1


if __name__ == '__main__':
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    from infra.containers.environment import main as entry
    raise SystemExit(entry())
