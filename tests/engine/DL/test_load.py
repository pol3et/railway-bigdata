import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import threading
import time

import pytest


def test_loader_accepts_explicit_local_structural_models(capture, tmp_path):
    from railway_engine.documents.load.service import read_config
    config = dict(capture['config'], docling_artifacts_path=str(tmp_path/'models'))
    path = tmp_path/'loader.json'
    path.write_text(json.dumps(config))
    assert read_config(path) == config
    for invalid in ('relative/models', None, '', 42):
        path.write_text(json.dumps(dict(config, docling_artifacts_path=invalid)))
        with pytest.raises(ValueError):
            read_config(path)


def test_inventory_reverifies_bytes_and_preserves_occurrence(capture):
    from railway_engine.documents.load.service import inventory
    result = inventory(capture['config'])
    row = result['items'][0]
    assert row['status'] == 'verified'
    assert row['captured_at'] == capture['item']['handoff']['captured_at']
    assert row['doc_type'] == 'audit_report'
    assert row['sha256'] == capture['sha'] and row['byte_count'] == len(capture['data'])
    assert row['published'] is False and row['page_count'] is None
    assert result['verified'] == 1


@pytest.mark.parametrize('condition,status', [('missing','missing'),('changed','integrity_failed'),('empty','integrity_failed')])
def test_inventory_never_calls_missing_or_changed_bytes_ready(capture, condition, status):
    from railway_engine.documents.load.service import inventory
    if condition == 'missing': capture['path'].unlink()
    else: capture['path'].write_bytes(b'changed' if condition == 'changed' else b'')
    result = inventory(capture['config'])
    assert result['verified'] == 0 and result['items'][0]['status'] == status
    assert result['items'][0]['published'] is False


def test_unknown_capture_time_not_replaced_by_manifest_time(capture):
    from railway_engine.documents.load.service import inventory
    item = capture['item']; item['handoff'].pop('captured_at')
    capture['manifest'].write_text(json.dumps(dict(captured_at='2026-11-16T00:00:00Z', items=[item])))
    assert inventory(capture['config'])['items'][0]['captured_at'] is None


@pytest.mark.parametrize('change', ['duplicate','unknown','hash_conflict'])
def test_inventory_rejects_conflicting_identities(capture, change):
    from railway_engine.documents.load.service import inventory
    if change == 'unknown': capture['config']['capture_ids'] = ['unknown']
    else:
        items = [capture['item']]
        if change == 'duplicate': items *= 2
        else: items[0]['handoff']['artifact_sha256'] = '0' * 64
        capture['manifest'].write_text(json.dumps(dict(items=items)))
    with pytest.raises(ValueError): inventory(capture['config'])


def promote(capture, **kw):
    from railway_engine.documents.load.transfer import promote
    return promote(capture['config']['source_root'], capture['config']['raw_root'], capture['sha'],
                   capture['item']['byte_count'], mount_marker=capture['marker'], **kw)


def test_promotion_retry_concurrent_has_one_inode(capture):
    with ThreadPoolExecutor(max_workers=4) as workers:
        results = list(workers.map(lambda _: promote(capture), range(8)))
    dest = Path(results[0])
    assert all(Path(p) == dest for p in results)
    assert dest.read_bytes() == capture['data']
    assert dest.stat().st_ino == capture['path'].stat().st_ino


def test_existing_conflicting_payload_never_overwritten(capture):
    from railway_engine.storage.store import IntegrityError
    dest = Path(capture['config']['raw_root']) / capture['path'].relative_to(capture['config']['source_root'])
    dest.parent.mkdir(parents=True); dest.write_bytes(b'conflicting bytes')
    with pytest.raises(IntegrityError): promote(capture)
    assert dest.read_bytes() == b'conflicting bytes' and capture['path'].read_bytes() == capture['data']


@pytest.mark.parametrize('where', ['source','destination'])
def test_symlink_paths_refuse(capture, where, tmp_path):
    from railway_engine.storage.store import IntegrityError
    if where == 'source':
        capture['path'].unlink(); outside = tmp_path/'outside'; outside.write_bytes(capture['data'])
        capture['path'].symlink_to(outside)
    else: (Path(capture['config']['raw_root'])/'sha256').symlink_to(Path(capture['config']['source_root'])/'sha256')
    with pytest.raises((OSError, IntegrityError)): promote(capture)
    assert not (tmp_path/'outside').exists() or (tmp_path/'outside').read_bytes() == capture['data']


@pytest.mark.parametrize('mode', ['cancel','deadline'])
def test_stopped_promotion_leaves_valid_original(capture, mode):
    event = threading.Event()
    if mode == 'cancel': event.set()
    with pytest.raises(TimeoutError): promote(capture, cancel=event, deadline=time.monotonic()-1 if mode=='deadline' else time.monotonic()+10)
    assert capture['path'].read_bytes() == capture['data']
    assert not (Path(capture['config']['raw_root'])/'sha256').exists()
