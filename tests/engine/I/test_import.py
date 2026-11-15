"""I's frozen corpus checks; RAIL_LEGACY_MANIFEST supplies the unchanged originals."""
import hashlib
import json
import os
from decimal import Decimal
from pathlib import Path

import pytest

from railway_engine.seed_import import prepare, verify_manifest, FROZEN_SHA256


@pytest.fixture(scope='session')
def manifest():
    path = Path(os.environ.get('RAIL_LEGACY_MANIFEST', 'prototype/datasets/seed.json'))
    assert path.is_file(), 'Supply RAIL_LEGACY_MANIFEST pointing to the frozen seed and originals'
    return path


@pytest.fixture(scope='session')
def prepared(manifest):
    return prepare(manifest)


def test_every_legacy_id_accounted_for(prepared):
    assert len(prepared.accounting) == 404
    assert len({r['legacy_id'] for r in prepared.accounting}) == 404
    assert all(r['action'] in {'re-read', 'replaced', 'imported', 'excluded'} and r['reason'] for r in prepared.accounting)
    assert len([r for r in prepared.observations if r['source_key'] == 'rail_go_total']) == 88
    assert len([r for r in prepared.observations if r['source_key'] == 'rail_if_line_tr']) == 280


def test_all_original_pointers_resolve(prepared):
    assert len(prepared.artifacts) == 7  # Seed plus six distinct held files.
    for row in prepared.observations + prepared.money:
        assert row['pointer_resolved']
        assert row['artifact_sha'] in prepared.artifacts
    assert {r['selector']['selector_type'] for r in prepared.observations + prepared.money} >= {'json_pointer', 'csv_cell', 'sheet_cell', 'xpath'}


def test_two_contract_balance_rows(prepared):
    assert [(r['balance_role'], r['value']) for r in prepared.money] == [('before', Decimal('103999881.54')), ('after', Decimal('106997040.09'))]
    assert all(r['basis'] == 'inherited' and r['currency'] == 'EUR' for r in prepared.money)


def test_derived_csv_never_claims_original(prepared):
    derived = [r for r in prepared.observations if r['source_key'] in {'DSD_INFRINV@DF_INFRINV', 'punctuality_2024'}]
    assert len(derived) == 102
    assert {r['basis'] for r in derived} == {'inherited_unverified'}
    assert all(r['selector']['selector_type'] == 'csv_cell' for r in derived)
    national = next(r for r in prepared.observations if r['source_key'] == 'stataustria-freight')
    assert national['value'] == Decimal('94417959')
    assert national['publisher'] != next(r for r in prepared.observations if r['source_key'] == 'rail_go_total')['publisher']


def test_relations_have_no_fake_decision(prepared):
    assert len(prepared.relations) == 4
    assert all(r['method'] == 'legacy_rule' and r['score'] is None and r['decision'] is None for r in prepared.relations)
    assert {r['legacy_predicate'] for r in prepared.relations} == {'tested_by', 'compared_with', 'conditional_on', 'modified_to'}


def test_legacy_decimal_change_exact(prepared):
    before, after = prepared.money
    assert after['value'] - before['value'] == Decimal('2997158.55')
    rates = [r for r in prepared.observations if r.get('metric') == 'accident_rate']
    assert all(not isinstance(r['value'], float) for r in rates)


def test_hash_mismatch_fails_before_reading_sources(manifest, tmp_path):
    broken = tmp_path / 'seed.json'
    broken.write_bytes(manifest.read_bytes() + b' ')
    with pytest.raises(ValueError, match='manifest hash'):
        verify_manifest(broken)


def test_duplicate_ids_rejected(manifest, tmp_path):
    data = json.loads(manifest.read_text())
    data['records'].append(data['records'][0])
    path = tmp_path / 'seed.json'
    path.write_text(json.dumps(data))
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    with pytest.raises(ValueError, match='duplicate legacy'):
        verify_manifest(path, expected_sha=sha)


def test_path_escape_rejected(manifest, tmp_path):
    data = json.loads(manifest.read_text())
    data['sources'][0]['file'] = '../outside.json'
    path = tmp_path / 'seed.json'
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='path'):
        prepare(path, expected_sha=hashlib.sha256(path.read_bytes()).hexdigest())


def test_frozen_manifest_hash(manifest):
    assert hashlib.sha256(manifest.read_bytes()).hexdigest() == FROZEN_SHA256


def test_missing_jsonstat_cells_are_explicit():
    from railway_engine.seed_import.readers import jsonstat
    data = b'{"id":["freq","time"],"size":[1,3],"dimension":{"freq":{"category":{"index":{"A":0}}},"time":{"category":{"index":{"2022":0,"2023":1,"2024":2}}}},"value":{"0":100},"status":{"1":"c"}}'
    cells = list(jsonstat(data))
    assert [(r['value'],r['missing_reason']) for r in cells] == [(Decimal('100'),None),(None,'suppressed'),(None,'not_observed')]


def test_cli_verify_only_writes_accounting(manifest, tmp_path):
    from railway_engine.seed_import.cli import main
    out = tmp_path / 'accounting.json'
    assert main(['import','--manifest',str(manifest),'--verify-only','--out',str(out)]) == 0
    data = json.loads(out.read_text())
    assert len(data['accounting']) == 404
    assert data['published'] is False


def test_handoff_requires_matching_expected_hash(tmp_path):
    from railway_engine.seed_import import verify_handoff
    path = tmp_path / 'handoff.csv'
    path.write_text('id,value\na,100\n')
    with pytest.raises(ValueError, match='handoff hash'):
        verify_handoff(path, '0'*64)
    held = verify_handoff(path, hashlib.sha256(path.read_bytes()).hexdigest())
    assert held['bytes'] == path.read_bytes()


def test_source_hash_mismatch_rejected(manifest, tmp_path):
    data = json.loads(manifest.read_text())
    data['sources'] = data['sources'][:1]
    data['records'] = [r for r in data['records'] if r['source_id']==data['sources'][0]['id']]
    data['sources'][0]['file'] = 'source.json'
    (tmp_path / 'source.json').write_text('{}')
    path = tmp_path / 'seed.json'
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='source hash'):
        prepare(path, expected_sha=hashlib.sha256(path.read_bytes()).hexdigest())
