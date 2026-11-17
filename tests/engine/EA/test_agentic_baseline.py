"""The historical parser evidence survives removal of the live grammar."""
import json

from railway_engine.evaluation.agentic.bank import ROOT, digest


def test_recorded_baseline_is_pinned_and_has_no_quality_claim():
    path = ROOT / 'config/eval/baseline.json'
    assert path.is_file(), 'capture baseline before retiring grammar'
    data = json.loads(path.read_text())
    assert data['sha256'] == digest({k: v for k, v in data.items() if k != 'sha256'})
    assert data['source_commit'] == '0b3b3da8ad9479e9edbd9a8c661d7839bd34008e'
    assert data['numeric_execution'] is False
    assert len(data['records']) == 100
    assert len({r['case_id'] for r in data['records']}) == 100
    assert next(r for r in data['records'] if r['case_id'] == 'L1')['observation']['parsed']
