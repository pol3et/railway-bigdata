"""Image provenance against real temporary inputs and an in-memory Docker boundary."""
from concurrent.futures import ThreadPoolExecutor
import importlib
import json
from pathlib import Path
import time

import pytest

from test_platform import write_assets

ROOT = Path(__file__).resolve().parents[3]


def images():
    assert (ROOT / 'infra/containers/image_sets.py').exists(), 'image provenance missing'
    return importlib.import_module('infra.containers.image_sets')


@pytest.fixture
def inputs(tmp_path):
    files = {'src/railway_engine/example.py': 'print(1)', 'web/app/page.tsx': 'export default 1',
             'web/package-lock.json': '{}', 'uv.lock': 'locked', 'pyproject.toml': '[project]',
             'README.md': 'example', 'labelling/compiler.py': 'x=1'}
    for kind in ('runtime', 'document', 'web'):
        recipe = 'COPY web ./\n' if kind == 'web' else 'COPY pyproject.toml uv.lock README.md ./\nCOPY src ./src\nCOPY labelling ./labelling\n'
        if kind == 'document':
            recipe += 'COPY --from=model_assets . /models/\n'
        files[f'infra/containers/{kind}.Dockerfile'] = 'FROM example\n' + recipe
        files[f'infra/containers/{kind}.Dockerfile.dockerignore'] = '**/.env*\n**/__pycache__\n**/*.pyc\nweb/node_modules\n'
    for relative, content in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    assets = tmp_path / 'models'
    assets.mkdir()
    write_assets(assets)
    return tmp_path, assets


def digests(root, assets, platform='linux/arm64'):
    return images().fingerprints(root, platform, assets)


def test_source_change_invalidates_only_affected_images(inputs):
    root, assets = inputs
    before = digests(root, assets)
    (root / 'src/railway_engine/example.py').write_text('print(2)')
    after = digests(root, assets)
    assert after['runtime'] != before['runtime']
    assert after['document'] != before['document']
    assert after['web'] == before['web']
    (root / 'web/app/page.tsx').write_text('export default 2')
    web = digests(root, assets)
    assert web['web'] != after['web']
    assert web['runtime'] == after['runtime']


def test_cache_and_secret_files_are_not_read_or_hashed(inputs):
    root, assets = inputs
    before = digests(root, assets)
    for relative in ('web/.env.fixture', 'web/node_modules/x', 'src/railway_engine/__pycache__/x.pyc'):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('synthetic-must-not-enter-context')
    assert digests(root, assets) == before


@pytest.mark.parametrize('relative,affected', [('uv.lock', {'runtime', 'document'}),
                                             ('web/package-lock.json', {'web'})])
def test_lock_change_invalidates_consumers(inputs, relative, affected):
    root, assets = inputs
    before = digests(root, assets)
    (root / relative).write_text('changed')
    after = digests(root, assets)
    assert {kind for kind in before if before[kind] != after[kind]} == affected


def test_platform_and_verified_assets_affect_identity(inputs):
    root, assets = inputs
    before = digests(root, assets)
    assert all(digests(root, assets, 'linux/amd64')[k] != before[k] for k in before)
    (assets / 'bge-m3/weights.bin').write_bytes(b'bad')
    with pytest.raises(ValueError, match='hash'):
        digests(root, assets)


def test_copy_symlink_cannot_escape_root(inputs):
    root, assets = inputs
    (root / 'web/escape').symlink_to(root.parent)
    with pytest.raises(ValueError, match='symlink'):
        digests(root, assets)


def test_missing_input_refuses(inputs):
    root, assets = inputs
    (root / 'uv.lock').unlink()
    with pytest.raises(ValueError, match='input'):
        digests(root, assets)


class DockerImages:
    def __init__(self):
        self.refs = {}
        self.builds = []
        self.fail = False

    def inspect(self, ref):
        return self.refs.get(ref)

    def build(self, root, kind, ref, digest, platform, lifecycle, lane, assets):
        self.builds.append(kind)
        time.sleep(.02)
        if self.fail:
            raise RuntimeError('build failed')
        self.refs[ref] = {'id': 'sha256:' + digest, 'labels': {
            'io.railway.repo': 'railway-bigdata', 'io.railway.lifecycle': lifecycle,
            'io.railway.input-sha256': digest, 'io.railway.kind': kind,
            'io.railway.platform': platform, **({'io.railway.lane': lane} if lane else {})}}


@pytest.fixture
def image_store(inputs, monkeypatch):
    mod = images()
    root, assets = inputs
    fake = DockerImages()
    monkeypatch.setattr(mod, 'inspect_image', fake.inspect)
    monkeypatch.setattr(mod, 'build_image', fake.build)
    monkeypatch.setattr(mod, 'promote_image', lambda source, target: fake.refs.__setitem__(target, fake.refs[source]))
    monkeypatch.setattr(mod, 'remove_image', lambda ref: fake.refs.pop(ref, None))
    monkeypatch.setattr(mod, 'host_platform', lambda: 'linux/arm64')
    monkeypatch.setattr(mod, 'model_assets', lambda: assets)
    monkeypatch.setattr(mod, 'revision_at', lambda *a, **kw: 'a'*40)
    return mod, root, assets, fake


def test_manifest_reuses_ids_across_lanes_without_builds(image_store):
    mod, root, _, fake = image_store
    manifest = root / 'manifest.json'
    mod.build_manifest(root, shared=True, lane=None, revision='HEAD', output=manifest)
    assert fake.builds == ['runtime', 'document', 'web']
    fake.builds.clear()
    first = mod.resolve_images(root, manifest, 'b-env')
    second = mod.resolve_images(root, manifest, 'another-lane')
    assert first == second
    assert fake.builds == []
    assert len(first) == 3


def test_missing_and_stale_images_rebuild_only_consumers(image_store):
    mod, root, _, fake = image_store
    manifest = root / 'manifest.json'
    mod.build_manifest(root, shared=True, lane=None, revision='HEAD', output=manifest)
    web = json.loads(manifest.read_text())['images']['web']['ref']
    del fake.refs[web]
    fake.builds.clear()
    result = mod.resolve_images(root, manifest, 'b-env')
    assert fake.builds == ['web']
    assert result['RAIL_WEB_IMAGE'].startswith('b-env-web:inputs-')
    fake.builds.clear()
    (root / 'src/railway_engine/example.py').write_text('updated')
    mod.resolve_images(root, manifest, 'b-env')
    assert fake.builds == ['runtime', 'document']


@pytest.mark.parametrize('mutation', ['version', 'id', 'digest'])
def test_contradictory_manifest_refuses(image_store, mutation):
    mod, root, _, _ = image_store
    manifest = root / 'manifest.json'
    mod.build_manifest(root, shared=True, lane=None, revision='HEAD', output=manifest)
    data = json.loads(manifest.read_text())
    if mutation == 'version':
        data['schema_version'] = 999
    elif mutation == 'id':
        data['images']['runtime']['id'] = 'sha256:' + 'b'*64
    else:
        data['images']['runtime']['input_sha256'] = 'b'*64
    manifest.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        mod.resolve_images(root, manifest, 'b-env')


def test_concurrent_builds_publish_once_and_atomically(image_store):
    mod, root, _, fake = image_store
    with ThreadPoolExecutor(2) as pool:
        futures = [pool.submit(mod.build_manifest, root, shared=True, lane=None,
                               revision='HEAD', output=root / f'm{i}.json') for i in range(2)]
        for future in futures:
            future.result()
    assert fake.builds == ['runtime', 'document', 'web']
    assert json.loads((root / 'm0.json').read_text()) == json.loads((root / 'm1.json').read_text())


def test_partial_build_failure_does_not_publish(image_store):
    mod, root, _, fake = image_store
    fake.fail = True
    with pytest.raises(RuntimeError):
        mod.build_manifest(root, shared=True, lane=None, revision='HEAD', output=root / 'manifest.json')
    assert not (root / 'manifest.json').exists()
    fake.fail = False
    mod.build_manifest(root, shared=True, lane=None, revision='HEAD', output=root / 'manifest.json')
    assert (root / 'manifest.json').exists()


def test_repository_allowlist_excludes_metadata_and_retired_source(inputs):
    root, _ = inputs
    for relative in ('src/railway_engine.egg-info/PKG-INFO', 'src/railway_lakehouse/legacy.py'):
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('excluded fixture')
    for kind in ('runtime', 'document'):
        ignore = f'infra/containers/{kind}.Dockerfile.dockerignore'
        (root / ignore).write_bytes((ROOT / ignore).read_bytes())
        selected = {p.relative_to(root).as_posix() for p in images().copy_inputs(root, kind)}
        assert not any('egg-info' in p or 'railway_lakehouse' in p for p in selected)
        assert 'src/railway_engine/example.py' in selected


def test_input_change_during_build_never_publishes_manifest(image_store, monkeypatch):
    mod, root, _, fake = image_store
    build = fake.build
    def changing(*args, **kwargs):
        build(*args, **kwargs)
        (root / 'web/app/page.tsx').write_text('changed during build')
    monkeypatch.setattr(mod, 'build_image', changing)
    with pytest.raises(ValueError, match='changed'):
        mod.build_manifest(root, shared=True, lane=None, revision='HEAD', output=root / 'manifest.json')
    assert not (root / 'manifest.json').exists()


def test_changed_inputs_never_leave_a_reusable_image_tag(image_store, monkeypatch):
    mod, root, _, fake = image_store
    build = fake.build
    def changing(*args, **kwargs):
        build(*args, **kwargs)
        (root / 'src/railway_engine/example.py').write_text('changed during runtime build')
    monkeypatch.setattr(mod, 'build_image', changing)
    with pytest.raises(ValueError, match='changed'):
        mod.build_manifest(root, shared=True, lane=None, revision='HEAD', output=root / 'manifest.json')
    assert 'railway-engine-runtime:git-'+'a'*40 not in fake.refs


def test_browser_fingerprints_need_no_document_models(inputs):
    root, _ = inputs
    empty = root / 'empty-models'
    empty.mkdir()
    result = images().fingerprints(root, 'linux/arm64', empty, kinds=('runtime', 'web'))
    assert set(result) == {'runtime', 'web'}
    (root / 'src/railway_engine/example.py').write_text('changed')
    assert images().fingerprints(root, 'linux/arm64', empty, kinds=('runtime', 'web'))['runtime'] != result['runtime']
