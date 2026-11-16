"""Inspect capture identity without inventing publication, page counts or dates."""
import hashlib
import json
import os
from pathlib import Path
import stat

from railway_engine.storage import Storage
from railway_engine.storage.store import IntegrityError
from .transfer import check

CONFIG_KEYS = {'capture_manifest', 'source_root', 'raw_root', 'capture_ids', 'output_dir'}


class PublicationUnavailable(RuntimeError):
    """The registered input/family publisher has not been integrated yet."""


def read_config(path):
    config = json.loads(Path(path).read_text())
    if not isinstance(config, dict) or set(config) != CONFIG_KEYS:
        raise ValueError('Document load configuration has unexpected or missing keys')
    if not isinstance(config['capture_ids'], list) or not config['capture_ids'] or len(set(config['capture_ids'])) != len(config['capture_ids']):
        raise ValueError('Choose unique capture IDs')
    for key in CONFIG_KEYS - {'capture_ids'}:
        if not isinstance(config[key], str) or not Path(config[key]).is_absolute():
            raise ValueError('Document intake paths must be absolute')
    return config


def _verify(root, sha, count):
    """Walk below the trusted root without accepting symlink components."""
    fd = os.open(Path(root).resolve(strict=True), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        for part in Storage.key(sha).split('/')[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
            os.close(fd); fd = child
        with os.fdopen(os.open(sha, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), 'rb') as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise IntegrityError('Capture is not a regular file')
            if hashlib.file_digest(stream, 'sha256').hexdigest() != sha or stream.tell() != count or count <= 0:
                raise IntegrityError('Capture size or hash differs')
    finally:
        os.close(fd)


def inventory(config):
    """Byte verification is not database registration or document readiness."""
    manifest = json.loads(Path(config['capture_manifest']).read_text())
    items = manifest['items']; by_id = {row['id']: row for row in items}
    selected = config['capture_ids']
    if len(by_id) != len(items) or len(set(selected)) != len(selected) or set(selected) - set(by_id):
        raise ValueError('Capture identities are missing or duplicated')
    rows = []
    for identity in selected:
        item = by_id[identity]; handoff = item.get('handoff') or {}
        sha, count = item['sha256'], item['byte_count']
        Storage.key(sha)
        if handoff.get('artifact_sha256') != sha or type(count) is not int or count < 0:
            raise ValueError('Capture metadata disagrees with its handoff')
        row = dict(id=identity, sha256=sha, byte_count=count, fetch_id=item.get('fetch_id'),
                   captured_at=handoff.get('captured_at'), doc_type='audit_report' if handoff.get('doc_type_hint') == 'audit' else handoff.get('doc_type_hint'),
                   page_count=None, published=False, status='missing')
        # A resumed import may already have promoted the only available copy.
        for root in dict.fromkeys((config['raw_root'], config['source_root'])):
            try:
                _verify(root, sha, count)
                row['status'] = 'verified'; break
            except FileNotFoundError:
                continue
            except (OSError, IntegrityError):
                row['status'] = 'integrity_failed'; break
        rows.append(row)
    return dict(schema_version=1, items=rows, verified=sum(r['status']=='verified' for r in rows),
                publication='blocked: waiting for evpub merge')


def load(config, *, connection, storage, cancel, deadline):
    """Fail closed until the real evpub schemas/signatures land; no private shim."""
    check(cancel, deadline)
    inventory(config)
    raise PublicationUnavailable('Publication is blocked: waiting for evpub merge and its registered input/family API')
