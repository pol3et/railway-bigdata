"""Remove only exactly identified lane resources. Never traverse host mounts."""
import json
import re

from infra.containers.environment import (OperationError, docker, inspect_container,
                                           labels, lock, validate_lane)


def _container(identifier):
    data = inspect_container(identifier)
    return {'kind': 'container', 'resource': data['id'], 'id': data['id'],
            'labels': data['labels'] or {}, 'mounts': data['mounts']}


def _volume(name):
    template = ('{"id":{{json .Name}},"labels":{{json .Labels}},"created":{{json .CreatedAt}},'
                '"driver":{{json .Driver}},"options":{{json .Options}}}')
    data = json.loads(docker('volume', 'inspect', '--format', template, name))
    return {'kind': 'volume', 'resource': name, **data}


def _network(identifier):
    template = '{"id":{{json .Id}},"labels":{{json .Labels}}}'
    data = json.loads(docker('network', 'inspect', '--format', template, identifier))
    return {'kind': 'network', 'resource': data['id'], **data}


def _image(ref):
    template = '{"id":{{json .Id}},"labels":{{json .Config.Labels}}}'
    data = json.loads(docker('image', 'inspect', '--format', template, ref))
    return {'kind': 'image', 'resource': ref, **data}


def inventory(lane):
    validate_lane(lane)
    project = 'label=com.docker.compose.project=' + lane
    rows = [_container(i) for i in docker('ps', '-aq', '--filter', project).split()]
    rows += [_network(i) for i in docker('network', 'ls', '-q', '--filter', project).split()]
    rows += [_volume(i) for i in docker('volume', 'ls', '-q', '--filter', project).split()]
    ids = set(docker('image', 'ls', '-q', '--no-trunc', '--filter', 'label=io.railway.lane=' + lane).split())
    for identifier in sorted(ids):
        tags = json.loads(docker('image', 'inspect', '--format', '{{json .RepoTags}}', identifier)) or []
        rows.extend(_image(ref) for ref in tags)
    return rows


def inspect_resource(row):
    kind = row['kind']
    selectors = {'container': ['ps', '-aq', '--no-trunc'], 'network': ['network', 'ls', '-q', '--no-trunc'],
                 'volume': ['volume', 'ls', '-q'], 'image': ['image', 'ls', '--format', '{{.Repository}}:{{.Tag}}']}
    key = row['resource']
    if key not in docker(*selectors[kind]).splitlines():
        return None
    return {'container': _container, 'volume': _volume, 'network': _network, 'image': _image}[kind](key)


def owned(row, lane):
    tags = row.get('labels') or {}
    if row.get('external') or any(tags.get(k) != v for k, v in labels('lane', lane).items()):
        return False
    if row['kind'] == 'image':
        return bool(re.fullmatch(re.escape(lane) + r'-[a-z][a-z0-9-]*:inputs-[a-f0-9]{64}', row['resource']))
    # A name prefix is never sufficient evidence of project ownership.
    if tags.get('com.docker.compose.project') != lane:
        return False
    # Plugin/bind-backed volumes are external storage even with lane labels.
    if row['kind'] == 'volume' and (row.get('driver', 'local') != 'local' or row.get('options')):
        return False
    return True


def blockers(row, owned_containers):
    kind = row['kind']
    if kind == 'container':
        return []
    if kind == 'network':
        endpoints = json.loads(docker('network', 'inspect', '--format', '{{json .Containers}}', row['id'])) or {}
        ids = set(endpoints)
    else:
        selector = 'volume=' + row['resource'] if kind == 'volume' else 'ancestor=' + row['id']
        ids = set(docker('ps', '-aq', '--no-trunc', '--filter', selector).split())
    return sorted(ids - owned_containers)


def remove_resource(row):
    kind, identifier = row['kind'], row['resource']
    if kind == 'container':
        docker('container', 'stop', '--time', '10', identifier)
        docker('container', 'rm', identifier)  # No -v: mounts are never removed implicitly.
    else:
        docker(kind, 'rm', identifier)  # No force, prune, wildcards or Compose down.


def cleanup(lane: str, *, dry_run: bool) -> list[dict]:
    validate_lane(lane)
    with lock('project-' + lane):
        snapshot = inventory(lane)
        snapshot.sort(key=lambda r: (['container', 'network', 'volume', 'image'].index(r['kind']), r['resource']))
        own_containers = {r['id'] for r in snapshot if r['kind'] == 'container' and owned(r, lane)}
        plan = []
        for row in snapshot:
            action, reason = 'would_remove', 'verified lane ownership'
            if not owned(row, lane):
                action, reason = 'kept', 'ownership unproven or protected storage/tag'
            elif blockers(row, own_containers):
                action, reason = 'refused', 'resource has foreign attachments'
            plan.append({'resource': row['resource'], 'kind': row['kind'], 'action': action, 'reason': reason})
        print(json.dumps({'plan': plan, 'dry_run': dry_run}, sort_keys=True), flush=True)
        if dry_run:
            return plan
        # Reinspect exact identities under the same lock just before each mutation.
        for row, result in zip(snapshot, plan):
            if result['action'] != 'would_remove':
                continue
            try:
                current = inspect_resource(row)
                if current is None:
                    result.update(action='absent', reason='already absent')
                elif current != row or not owned(current, lane):
                    result.update(action='refused', reason='resource identity changed')
                elif blockers(current, set()):
                    result.update(action='refused', reason='resource still referenced')
                else:
                    remove_resource(current)
                    result.update(action='removed', reason='verified lane resource removed')
            except OperationError:
                result.update(action='failed', reason='Docker operation failed; retry after inspection')
        return plan
