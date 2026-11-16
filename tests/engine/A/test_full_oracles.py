"""Full retained legacy contract; sockets forbidden, no raw-store dependency."""
import io
import json
import socket

import pytest

from railway_engine.acquisition.stats.parser import parse_bytes, read_toc, structure_codes
from tests.engine.A.oracle import (
    MANIFEST, ROOT, baseline, batch_bytes, capture, expected_bytes, metadata,
)


@pytest.mark.parametrize('entry', MANIFEST['datasets'], ids=lambda e: e['dataset'])
def test_full_canonical_bytes(entry):
    batch = parse_bytes(capture(entry), entry['dataset'])
    assert batch_bytes(batch) == expected_bytes(entry)
    assert batch_bytes(baseline(entry)) == expected_bytes(entry)
    assert len(batch.cells) == entry['cells']
    assert batch.counters['series'] == entry['series']
    assert len(batch.diagnostics) == entry['diagnostics']


@pytest.mark.parametrize('entry', MANIFEST['datasets'], ids=lambda e: e['dataset'])
def test_every_locator_round_trip(entry):
    from railway_engine.api.evidence.statistics import decode_resolved
    from railway_engine.acquisition.stats.parser import decode_window
    from railway_engine.storage import Storage
    data = capture(entry)
    options = dict(rows_before=0, rows_after=0, columns=[])
    for cell in baseline(entry).cells:
        if cell.locator['row_ordinal']:
            window = decode_window(io.BytesIO(data), cell.locator, options)
            assert window['rows'][window['focus']['r']][window['focus']['c']] == cell.value_raw
            assert all(window['rows'][window['focus']['r']][window['header'].index(k)] == v
                       for k, v in cell.locator['key'].items())
        else:
            from railway_engine.acquisition.stats.registry import get_profile
            from railway_engine.documents.publication.lineage import config_digest
            profile = get_profile(entry['dataset'])
            manifest_sha = '0' * 64
            resolved = dict(display='full', retention='original_bytes',
                statistics_binding=dict(source_id=entry['source_id'], dataset=entry['dataset'], processor_version='1',
                    input_manifest_sha=manifest_sha, config_digest=config_digest(profile.config_digest, manifest_sha),
                    manifest=dict(recipe=dict(processor_key='acq.stats_parse@1', processor_version='1',
                        settings=dict(dataset=entry['dataset'], config_digest=profile.config_digest)))),
                capture=dict(selector=cell.locator, selector_type='csv_cell', artifact_sha=entry['sha256']),
                artifact=dict(source_id=entry['source_id'], byte_count=len(data),
                              sha256=entry['sha256'], storage_key=Storage.key(entry['sha256'])))
            assert decode_resolved(resolved, options, None, '/not-used', '/not-used', {}) == {
                'window': None, 'unavailable': {'code': 'ROW_ABSENT', 'retryable': False}}


def test_metadata_provenance_and_reconciliation():
    bootstrap = json.loads((ROOT / 'src/railway_engine/bootstrap/demo-captures.json').read_text())
    current = {e['item_key']: e for e in bootstrap['captures']}
    assert all(current[e['item_key']] == e for e in MANIFEST['verified_originals'])
    toc = {}
    for entry in MANIFEST['metadata']:
        data = metadata(entry)
        if entry['role'] == 'catalogue':
            toc.update(read_toc(data))
        else:
            assert entry['fixture_sha256'] == entry['sha256']  # byte-exact DSD bundle
            codes = structure_codes(data, entry['item_key'].split(':')[0])
            assert {'FREQ', 'UNIT', 'GEO'} <= codes.keys()
    for entry in MANIFEST['datasets']:
        if entry['dataset'] in toc:
            assert baseline(entry).counters['source_values'] == toc[entry['dataset']]['values']


def test_socket_guard():
    with pytest.raises(AssertionError, match='sockets'):
        socket.create_connection(('example.invalid', 443))
