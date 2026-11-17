"""C1 acceptance; synthetic returns are never human evidence."""
from copy import deepcopy
import json

import pytest

from railway_engine.evaluation.agentic.bank import load_bank, issue, import_return
from railway_engine.evaluation.agentic.runner import BaselineArm, run, write_report
from tests.engine.EA.agentic_support import ScorerArm as ScriptedArm


def test_bank_validates_and_remains_draft():
    bank = load_bank()
    assert len(bank) == 142
    assert len({c['id'] for c in bank}) == 142
    assert all(c['provenance']['label'] == 'draft' for c in bank)
    assert next(c for c in bank if c['id'] == 'X1')['must_not']['countries'] == ['AT']


def returned(bundle, *, synthetic=True, decision='confirmed'):
    case = bundle['cases'][0]
    return dict(schema_version='agentic-label-return/1', bundle_sha256=bundle['bundle_sha256'],
                assignee=bundle['assignee'], synthetic=synthetic, exported_at='2026-11-17T12:00:00Z',
                labels=[dict(case_id=case['id'], input_sha256=bundle['case_hashes'][case['id']],
                             decision=decision, expected=deepcopy(case['expected']),
                             must_not=deepcopy(case['must_not']), note='Synthetic test fixture' if synthetic else 'Reviewed')])


def test_synthetic_return_never_promotes_human_truth():
    bank = load_bank()
    bundle = issue(bank, assignee='synthetic-test', synthetic=True)
    result = import_return(bank, bundle, returned(bundle))
    assert result[0]['provenance']['label'] == 'draft'
    assert result[0]['provenance']['synthetic'] is True
    with pytest.raises(ValueError, match='synthetic'):
        import_return(bank, bundle, returned(bundle, synthetic=False))


@pytest.mark.parametrize('tamper', ['assignee', 'hash', 'case', 'duplicate', 'bank'])
def test_intake_rejects_identity_and_hash_tampering(tamper):
    bank = load_bank()
    bundle = issue(bank, assignee='synthetic-test', synthetic=True)
    payload = returned(bundle)
    if tamper == 'assignee': payload['assignee'] = 'other'
    if tamper == 'hash': payload['bundle_sha256'] = '0' * 64
    if tamper == 'case': payload['labels'][0]['input_sha256'] = '0' * 64
    if tamper == 'duplicate': payload['labels'] *= 2
    if tamper == 'bank': bank[0]['question'] += 'changed'
    with pytest.raises(ValueError):
        import_return(bank, bundle, payload)


def test_unsure_needs_note_and_stays_draft():
    bank = load_bank()
    bundle = issue(bank, assignee='synthetic-test', synthetic=True)
    payload = returned(bundle, decision='unsure')
    assert import_return(bank, bundle, payload)[0]['provenance']['label'] == 'draft'
    payload['labels'][0]['note'] = ''
    with pytest.raises(ValueError, match='note'):
        import_return(bank, bundle, payload)


def test_runner_scripted_and_baseline_reports(tmp_path):
    bank = load_bank()
    scripted = run(bank, ScriptedArm(), repeats=3)
    assert scripted['case_count'] == 142
    assert scripted['repeat_count'] == 3
    assert scripted['release_eligible'] is False
    baseline = run(bank, BaselineArm(), subset='pr')
    assert 0 < baseline['case_count'] < 100
    write_report(baseline, tmp_path / 'baseline')
    assert json.loads((tmp_path / 'baseline.json').read_text())['arm'] == 'baseline'
    assert (tmp_path / 'baseline.md').is_file()
