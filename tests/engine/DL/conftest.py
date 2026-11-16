"""Synthetic capture metadata; never publish through the retired unmanifested API."""
import hashlib
import json

import pytest


@pytest.fixture
def capture(tmp_path):
    data = b'%PDF-1.7\nsynthetic capture\n'
    sha = hashlib.sha256(data).hexdigest()
    source, raw = tmp_path / 'source', tmp_path / 'raw'
    source.mkdir(); raw.mkdir()
    (tmp_path / 'README.md').write_text('Synthetic mounted drive')
    path = source / f'sha256/{sha[:2]}/{sha[2:4]}/{sha}'
    path.parent.mkdir(parents=True); path.write_bytes(data)
    item = dict(id='audit', status='stored', sha256=sha, byte_count=len(data),
                fetch_id='00000000-0000-4000-8000-000000000001',
                handoff=dict(artifact_sha256=sha, media_type='application/pdf',
                             captured_at='2026-11-15T17:59:33Z', doc_type_hint='audit',
                             source_url='https://example.invalid/audit.pdf'))
    manifest = tmp_path / 'captures.json'
    manifest.write_text(json.dumps(dict(captured_at='2026-11-16T00:00:00Z', items=[item])))
    config = dict(capture_manifest=str(manifest), source_root=str(source), raw_root=str(raw),
                  capture_ids=['audit'], output_dir=str(tmp_path / 'output'))
    return dict(data=data, sha=sha, path=path, item=item, manifest=manifest, config=config,
                marker=tmp_path / 'README.md')
