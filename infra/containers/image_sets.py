"""Verified reusable images. Identity covers COPY inputs, recipes, platform and offline assets."""
import fnmatch
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
from uuid import uuid4
from urllib.parse import urlsplit

from infra.containers.environment import (OperationError, Refused, docker, labels, lock,
                                           run, validate_lane)
from infra.containers.platform_ops import external_paths, verify_assets

KINDS = ('runtime', 'document', 'web')


def host_platform():
    value = os.environ.get('DOCKER_DEFAULT_PLATFORM') or docker('info', '--format', '{{.OSType}}/{{.Architecture}}')
    value = value.replace('/aarch64', '/arm64').replace('/x86_64', '/amd64')
    if not re.fullmatch(r'linux/(arm64|amd64)(/v[0-9]+)?', value):
        raise Refused('unsupported image platform')
    return value


def model_assets():
    return external_paths(os.environ)['RAIL_MODEL_CACHE_ROOT']


def _pattern(pattern):
    """Docker path glob: ** crosses directories, * and ? do not."""
    out = ''
    i = 0
    while i < len(pattern):
        if pattern[i:i+3] == '**/':
            out += '(?:.*/)?'
            i += 3
        elif pattern[i:i+2] == '**':
            out += '.*'
            i += 2
        elif pattern[i] == '*':
            out += '[^/]*'
            i += 1
        elif pattern[i] == '?':
            out += '[^/]'
            i += 1
        elif pattern[i] in '[]':
            raise Refused('unsupported Docker ignore character class')
        else:
            out += re.escape(pattern[i])
            i += 1
    return re.compile(out + '$')


def ignored(relative, rules):
    parts = Path(relative).parts
    prefixes = ['/'.join(parts[:i]) for i in range(1, len(parts)+1)]
    result = False
    for pattern, exclude in rules:
        if any(pattern.fullmatch(p) for p in prefixes):
            result = exclude
    return result


def _rules(path):
    rules = []
    if not path.exists():
        return rules
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith('#') or line == '.':
            continue
        exclude = not line.startswith('!')
        pattern = line if exclude else line[1:]
        pattern = pattern.strip('/')
        # Docker's patterns are relative to the context root; ** is explicit.
        rules.append((_pattern(pattern), exclude))
    return rules


def _safe(path, root):
    if not path.resolve().is_relative_to(root.resolve()):
        raise Refused('COPY symlink escapes build root')
    parts = path.relative_to(root).parts
    if any(p.startswith('.env') or p in {'.git', '.venv', 'node_modules', '__pycache__',
                                        '.ssh', '.aws', '.kube', '.docker', 'secrets.env',
                                        'auth.json'} for p in parts):
        raise Refused('unsafe file selected by COPY inputs')
    if path.suffix in {'.pem', '.key', '.sqlite', '.db'}:
        raise Refused('unsafe file selected by COPY inputs')


def copy_inputs(root, kind):
    root = Path(root)
    recipe = root / f'infra/containers/{kind}.Dockerfile'
    ignore = recipe.with_name(recipe.name + '.dockerignore')
    if not ignore.is_file():
        ignore = root / '.dockerignore'
    if not recipe.is_file():
        raise Refused('Dockerfile input missing')
    rules = _rules(ignore)
    selected = {recipe}
    if ignore.is_file():
        selected.add(ignore)
    text = recipe.read_text().replace('\\\n', ' ')
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        operation, _, rest = line.partition(' ')
        if operation.upper() == 'ADD':
            raise Refused('ADD requires an explicit input contract; use COPY')
        if operation.upper() != 'COPY':
            continue
        tokens = shlex.split(rest) if not rest.startswith('[') else json.loads(rest)
        if tokens and tokens[0].startswith('--from='):
            if tokens[0] != '--from=model_assets' or kind != 'document':
                raise Refused('unknown COPY build context')
            continue
        if any(t.startswith('--') for t in tokens):
            raise Refused('unsupported COPY option')
        if len(tokens) < 2:
            raise Refused('invalid COPY inputs')
        for source in tokens[:-1]:
            if Path(source).is_absolute() or '..' in Path(source).parts or '$' in source:
                raise Refused('invalid COPY input path')
            matches = list(root.glob(source))
            if not matches:
                raise Refused('COPY input missing')
            found = False
            for base in matches:
                # os.walk does not follow directory symlinks. Never traverse cache/secret roots.
                pending = [base]
                while pending:
                    path = pending.pop()
                    relative = path.relative_to(root).as_posix()
                    if path.is_symlink():
                        if not ignored(relative, rules):
                            _safe(path, root)
                            selected.add(path)
                            found = True
                        continue
                    is_ignored = ignored(relative, rules)
                    if not is_ignored:
                        _safe(path, root)
                        selected.add(path)
                        found = True
                    if path.is_dir():
                        if path.name in {'.git', '.venv', 'node_modules', '__pycache__'} and is_ignored:
                            continue
                        pending.extend(path.iterdir())
            if not found:
                raise Refused('COPY input absent from build context')
    return sorted(selected)


def _digest_file(hasher, path, root):
    relative = path.relative_to(root).as_posix()
    mode = path.lstat().st_mode
    metadata = [relative, stat.S_IMODE(mode), 'link' if path.is_symlink() else 'dir' if path.is_dir() else 'file']
    hasher.update(json.dumps(metadata, separators=(',', ':')).encode() + b'\0')
    if path.is_symlink():
        hasher.update(os.readlink(path).encode() + b'\0')
    elif path.is_file():
        with path.open('rb') as stream:
            hasher.update(hashlib.file_digest(stream, 'sha256').digest())


def fingerprints(root, platform, assets, *, kinds=KINDS):
    root = Path(root)
    if not kinds or not set(kinds) <= set(KINDS) | {'keyword'}:
        raise Refused('unknown or empty image selection')
    if 'document' in kinds:
        verify_assets(assets)
    result = {}
    for kind in kinds:
        digest = hashlib.sha256(('rail-image/1\0' + platform + '\0' + kind).encode())
        for path in copy_inputs(root, kind):
            _digest_file(digest, path, root)
        if kind == 'document':
            digest.update((Path(assets) / 'offline-assets.json').read_bytes())
        result[kind] = digest.hexdigest()
    return result


def revision_at(root, revision='HEAD', *, clean=False):
    head = run(['git', 'rev-parse', '--verify', 'HEAD'], cwd=root)
    requested = run(['git', 'rev-parse', '--verify', '--end-of-options', revision + '^{commit}'], cwd=root)
    if requested != head or not re.fullmatch('[0-9a-f]{40}', head):
        raise Refused('build revision must be checked out at HEAD')
    if clean:
        inputs = {p.relative_to(root).as_posix() for k in KINDS for p in copy_inputs(root, k) if not p.is_dir()}
        tracked = set(run(['git', 'ls-files', '-z'], cwd=root).split('\0'))
        changed = set(run(['git', 'diff', 'HEAD', '--name-only', '-z'], cwd=root).split('\0'))
        if inputs - tracked or inputs & changed:
            raise Refused('shared images require clean committed build inputs')
    return head


def inspect_image(ref):
    if not docker('image', 'ls', '-q', '--no-trunc', ref):
        return None
    template = '{"id":{{json .Id}},"labels":{{json .Config.Labels}}}'
    return json.loads(docker('image', 'inspect', '--format', template, ref))


def package_build_args(kind, env):
    if kind not in ('runtime', 'keyword', 'web'):
        return []
    keys = ('RAIL_NPM_REGISTRY',) if kind == 'web' else ('RAIL_PYPI_INDEX_URL',)
    result = []
    for key in keys:
        value = env.get(key)
        if not value:
            continue
        parsed = urlsplit(value)
        if (parsed.scheme != 'https' or not parsed.hostname or parsed.username or parsed.password
                or parsed.query or parsed.fragment):
            raise Refused('Package mirror must be a public HTTPS URL without credentials')
        result.extend(['--build-arg', key+'='+value])
    return result


def build_image(root, kind, ref, digest, platform, lifecycle, lane, assets):
    args = ['docker', 'build', '--platform', platform, '--tag', ref,
            '--file', str(root / f'infra/containers/{kind}.Dockerfile')]
    args.extend(package_build_args(kind, os.environ))
    tags = {**labels(lifecycle, lane), 'io.railway.kind': kind,
            'io.railway.input-sha256': digest, 'io.railway.platform': platform}
    for key, value in tags.items():
        args.extend(['--label', f'{key}={value}'])
    if kind == 'document':
        args.extend(['--build-context', 'model_assets=' + str(assets)])
    print(json.dumps({'resource': ref, 'action': 'building', 'kind': kind}), flush=True)
    # Build output contains public recipe/dependency diagnostics and belongs in
    # the caller's transcript. Runtime commands still use the sanitized runner.
    subprocess.run([*args, str(root)], check=True, timeout=3600)


def promote_image(staging, ref):
    docker('image', 'tag', staging, ref)


def remove_image(ref):
    docker('image', 'rm', ref)


def _verify(image, kind, digest, platform, *, expected_id=None):
    wanted = {'io.railway.repo': 'railway-bigdata', 'io.railway.kind': kind,
              'io.railway.input-sha256': digest, 'io.railway.platform': platform}
    if not image or any((image.get('labels') or {}).get(k) != v for k, v in wanted.items()):
        raise Refused('contradictory image provenance')
    if not re.fullmatch(r'sha256:[a-f0-9]{64}', image.get('id', '')):
        raise Refused('invalid image identity')
    if expected_id is not None and image['id'] != expected_id:
        raise Refused('image identity differs from manifest')
    return image


def _ensure(root, kind, digest, platform, assets, *, lane=None, revision=None):
    lifecycle = 'shared' if revision else 'lane' if lane else 'system'
    ref = (f'railway-engine-{kind}:git-{revision}' if revision else
           f'{lane or "railway-engine"}-{kind}:inputs-{digest}')
    with lock(f'image-{kind}-{digest}', timeout=930):
        image = inspect_image(ref)
        if image is None:
            staging = ref.split(':')[0] + ':building-' + uuid4().hex
            try:
                build_image(root, kind, staging, digest, platform, lifecycle, lane, assets)
                candidate = _verify(inspect_image(staging), kind, digest, platform)
                if fingerprints(root, platform, assets, kinds=(kind,))[kind] != digest:
                    raise Refused('build inputs changed; reusable image tag not published')
                if revision and revision_at(root, revision, clean=True) != revision:
                    raise Refused('build revision changed; reusable image tag not published')
                promote_image(staging, ref)
                image = _verify(inspect_image(ref), kind, digest, platform, expected_id=candidate['id'])
            finally:
                if inspect_image(staging) is not None:
                    remove_image(staging)
        _verify(image, kind, digest, platform)
        return {'ref': ref, 'id': image['id'], 'input_sha256': digest}


def _load_manifest(path):
    path = Path(path)
    if path.stat().st_size > 16384:
        raise Refused('image manifest too large')
    try:
        data = json.loads(path.read_text())
        if data['schema_version'] != 1 or set(data['images']) != set(KINDS):
            raise ValueError()
        if not re.fullmatch('[0-9a-f]{40}', data['revision']):
            raise ValueError()
        if data['scope'] not in {'shared', 'lane'}:
            raise ValueError()
        if data['scope'] == 'lane':
            validate_lane(data['lane'])
        elif data['lane'] is not None:
            raise ValueError()
        for kind, image in data['images'].items():
            digest = image['input_sha256']
            if not re.fullmatch('[a-f0-9]{64}', digest) or not re.fullmatch('sha256:[a-f0-9]{64}', image['id']):
                raise ValueError()
            expected = (f'railway-engine-{kind}:git-{data["revision"]}' if data['scope'] == 'shared'
                        else f'{data["lane"]}-{kind}:inputs-{digest}')
            if image['ref'] != expected:
                raise ValueError()
        return data
    except (KeyError, TypeError, ValueError):
        raise Refused('unsupported or invalid image manifest') from None


def build_manifest(root, *, shared, lane, revision, output):
    root = Path(root)
    if lane:
        validate_lane(lane)
    rev = revision_at(root, revision, clean=shared)
    platform, assets = host_platform(), model_assets()
    inputs = fingerprints(root, platform, assets)
    selected = {kind: _ensure(root, kind, inputs[kind], platform, assets,
                              lane=lane, revision=rev if shared else None) for kind in KINDS}
    if inputs != fingerprints(root, platform, assets) or rev != revision_at(root, revision, clean=shared):
        raise Refused('build inputs changed; manifest not published')
    data = {'schema_version': 1, 'revision': rev, 'platform': platform, 'images': selected,
            'scope': 'shared' if shared else 'lane', 'lane': lane}
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + '.' + uuid4().hex + '.tmp')
    try:
        with temporary.open('x') as stream:
            json.dump(data, stream, sort_keys=True, indent=2)
            stream.write('\n')
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)
    return data


def resolve_images(root: Path, manifest: Path | None, lane: str | None) -> dict[str, str]:
    if lane:
        validate_lane(lane)
    root = Path(root)
    platform, assets = host_platform(), model_assets()
    inputs = fingerprints(root, platform, assets)
    data = _load_manifest(manifest) if manifest else None
    selected = {}
    for kind in KINDS:
        previous = data['images'][kind] if data else None
        if previous:
            actual = inspect_image(previous['ref'])
            if actual:
                _verify(actual, kind, previous['input_sha256'], data['platform'], expected_id=previous['id'])
                if data['platform'] == platform and inputs[kind] == previous['input_sha256']:
                    selected[kind] = previous['ref']
                    continue
        selected[kind] = _ensure(root, kind, inputs[kind], platform, assets, lane=lane)['ref']
    if inputs != fingerprints(root, platform, assets):
        raise Refused('inputs changed during image selection')
    return {f'RAIL_{kind.upper()}_IMAGE': ref for kind, ref in selected.items()}
