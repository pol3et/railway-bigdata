"""Build a reproducible archive from an explicit, checksum-pinned source list."""
import argparse
import gzip
import hashlib
import io
from pathlib import Path, PurePosixPath
import re
import tarfile
from uuid import uuid4


def selected_files(root, manifest):
    root = Path(root).expanduser().resolve(strict=True)
    selected = {}
    for line in Path(manifest).read_text().splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        try:
            digest, relative = line.split('  ', 1)
        except ValueError:
            raise ValueError('Expected SHA-256, two spaces, and a relative path') from None
        parts = PurePosixPath(relative).parts
        allowed = relative == 'README.md' or bool(re.fullmatch(
            r'(?:raw|eng-b/raw)/sha256/[a-f0-9]{2}/[a-f0-9]{2}/[a-f0-9]{64}', relative))
        if not allowed or relative in selected or not re.fullmatch('[a-f0-9]{64}', digest):
            raise ValueError('Invalid or duplicate source path/hash')
        if relative != 'README.md' and parts[-3:] != (digest[:2], digest[2:4], digest):
            raise ValueError('Hash-store path differs from expected hash')
        path = root
        for part in parts:
            path = path / part
            if path.is_symlink():
                raise ValueError('Source symlink is not allowed')
        if not path.is_file():
            raise ValueError('Source path missing: ' + relative)
        with path.open('rb') as stream:
            actual = hashlib.file_digest(stream, 'sha256').hexdigest()
        if actual != digest:
            raise ValueError('Source hash mismatch: ' + relative)
        selected[relative] = (path, digest)
    if 'README.md' not in selected:
        raise ValueError('Data-root marker path README.md is required')
    return dict(sorted(selected.items()))


def build_bundle(root, manifest, output):
    selected = selected_files(root, manifest)
    output = Path(output).expanduser()
    if output.exists():
        raise FileExistsError('Bundle already exists; choose a new output path')
    output.parent.mkdir(parents=True, exist_ok=True)
    temporary = output.with_name(output.name + '.' + uuid4().hex + '.tmp')
    checksums = ''.join(f'{sha}  {name}\n' for name, (_, sha) in selected.items()).encode()
    try:
        with temporary.open('xb') as raw, gzip.GzipFile(filename='', mode='wb', fileobj=raw, mtime=0) as compressed:
            with tarfile.open(fileobj=compressed, mode='w', format=tarfile.USTAR_FORMAT) as archive:
                for name, (path, expected) in selected.items():
                    content = path.read_bytes()
                    if hashlib.sha256(content).hexdigest() != expected:
                        raise ValueError('Source hash changed during build: ' + name)
                    entry = tarfile.TarInfo(name)
                    entry.size, entry.mode = len(content), 0o644
                    archive.addfile(entry, io.BytesIO(content))
                entry = tarfile.TarInfo('MANIFEST.sha256')
                entry.size, entry.mode = len(checksums), 0o644
                archive.addfile(entry, io.BytesIO(checksums))
        temporary.rename(output)
    finally:
        temporary.unlink(missing_ok=True)
    with output.open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    return dict(files=len(selected), byte_count=output.stat().st_size, sha256=digest)


def main():
    import json
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--manifest', required=True, type=Path)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--verify', action='store_true')
    args = parser.parse_args()
    if args.verify:
        print(json.dumps(dict(verified_files=len(selected_files(args.root, args.manifest)))))
        return
    if args.output is None:
        parser.error('--output is required when building')
    print(json.dumps(build_bundle(args.root, args.manifest, args.output), sort_keys=True))


if __name__ == '__main__':
    main()
