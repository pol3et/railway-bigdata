"""A portable source bundle must be reproducible and reject changed inputs."""
import hashlib
import tarfile

import pytest

from infra.containers.bundle import build_bundle


def fixture(tmp_path):
    source = tmp_path / 'source'
    source.mkdir()
    (source / 'README.md').write_text('Data root marker\n')
    payload = b'retained publisher bytes'
    sha = hashlib.sha256(payload).hexdigest()
    relative = f'raw/sha256/{sha[:2]}/{sha[2:4]}/{sha}'
    path = source / relative
    path.parent.mkdir(parents=True)
    path.write_bytes(payload)
    manifest = tmp_path / 'files.txt'
    marker_sha = hashlib.sha256((source / 'README.md').read_bytes()).hexdigest()
    manifest.write_text(f'{marker_sha}  README.md\n{sha}  {relative}\n')
    return source, manifest, path


def test_reproducible_source_only_bundle(tmp_path):
    source, manifest, _ = fixture(tmp_path)
    first, second = tmp_path / 'one.tar.gz', tmp_path / 'two.tar.gz'
    build_bundle(source, manifest, first)
    build_bundle(source, manifest, second)
    assert first.read_bytes() == second.read_bytes()
    with tarfile.open(first) as archive:
        assert len(archive.getmembers()) == 3
        checksums = archive.extractfile('MANIFEST.sha256').read().decode()
        for line in checksums.splitlines():
            sha, name = line.split('  ', 1)
            assert hashlib.sha256(archive.extractfile(name).read()).hexdigest() == sha
        assert all(m.isfile() and m.uid == m.gid == m.mtime == 0 for m in archive)


def test_changed_capture_leaves_no_bundle(tmp_path):
    source, manifest, path = fixture(tmp_path)
    path.write_bytes(b'changed')
    output = tmp_path / 'bundle.tar.gz'
    with pytest.raises(ValueError, match='hash'):
        build_bundle(source, manifest, output)
    assert not output.exists()


@pytest.mark.parametrize('relative', ['../escape', '/etc/passwd', '.env', 'models/weights.bin'])
def test_only_marker_and_hash_store_paths_are_allowed(tmp_path, relative):
    source, manifest, _ = fixture(tmp_path)
    manifest.write_text('a' * 64 + '  ' + relative + '\n')
    with pytest.raises(ValueError, match='path'):
        build_bundle(source, manifest, tmp_path / 'bundle.tar.gz')


def test_symlink_capture_is_rejected(tmp_path):
    source, manifest, path = fixture(tmp_path)
    copy = tmp_path / 'original'
    copy.write_bytes(path.read_bytes())
    path.unlink()
    path.symlink_to(copy)
    with pytest.raises(ValueError, match='symlink'):
        build_bundle(source, manifest, tmp_path / 'bundle.tar.gz')
