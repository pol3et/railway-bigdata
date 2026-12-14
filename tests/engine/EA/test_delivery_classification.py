"""Coverage delivery is reported alongside the frozen strict failure count."""
from copy import deepcopy

import pytest

from railway_engine.evaluation.checkpoint.measurement import summarize, markdown
from railway_engine.evaluation.checkpoint.defense import technical_failure
from test_defense_metrics import case, trial


@pytest.mark.parametrize('observed,expected', [
    ('decline', 'delivered_partial_coverage_refusal'),
    ('invalid_not_held', 'technical_fallback'),
    ('missing', 'unverified_partial_coverage'),
])
def test_partial_coverage_delivery_never_changes_strict_failure(observed, expected):
    row = dict(trial(status='partial', outcome='failed'), reason='UNSUPPORTED_SCOPE')
    row['answer'].update(answer_type='coverage', coverage=[{'state':'not_covered'}])
    before = deepcopy(row)
    record = dict(checks=[], phases=[{'tool_name':'decline', 'accepted':True}])
    if observed == 'invalid_not_held':
        record['checks'] = [{'id':'not_held_scope','passed':False,'reason':'INVALID_MODEL_OUTPUT'}]
        record['phases'] = [{'tool_name':'report_not_held','accepted':True}]
    observations = [] if observed == 'missing' else [{'run_id':'r','record':record}]
    report = summarize([case(answerable=False)], [row], [], observations=observations)
    counts = report['arms']['engine']['technical_outcomes']
    assert counts['strict_failures'] == 1 and counts[expected] == 1
    assert report['arms']['engine']['failed'] == 1
    assert report['arms']['engine']['refusal']['count'] == 0
    assert report['delivery_classifications'][0]['classification'] == expected
    assert 'Strict technical failures' in markdown(report)
    assert row == before and technical_failure(row)


def test_answerable_or_unresolved_partial_is_not_reported_as_expected_refusal():
    row = dict(trial(status='partial', outcome='unresolved'), reason='provider usage unresolved')
    row['answer'].update(answer_type='coverage', coverage=[{'state':'not_covered'}])
    observation = [{'run_id':'r', 'record':dict(checks=[], phases=[{'tool_name':'decline','accepted':True}])}]
    for answerable, outcome in [(False,'unresolved'), (True,'failed'), (None,'failed')]:
        report = summarize([case(answerable=answerable)], [dict(row,outcome=outcome)], [], observations=observation)
        assert report['arms']['engine']['technical_outcomes']['delivered_partial_coverage_refusal'] == 0


def test_defense_exports_both_counts_without_changing_trial(tmp_path):
    import json
    from railway_engine.evaluation.checkpoint.defense import write_results
    c = dict(case(answerable=False), source='synthetic', question='Synthetic scope', sources={})
    row = dict(trial(status='partial', outcome='failed'), reason='UNSUPPORTED_SCOPE')
    row['answer'].update(answer_type='coverage', coverage=[{'state':'not_covered'}])
    before = deepcopy(row)
    observations = [{'run_id':'r', 'record':dict(checks=[],phases=[{'tool_name':'decline','accepted':True}])}]
    report = write_results(tmp_path, dict(version='synthetic',cases=[]), [c], [row], [],
        dict(cases=[],missing_sources=[],relevance={}), development=True, reconciliation={},
        observations=observations)
    expected = report['arms']['engine']['technical_outcomes']
    assert expected['strict_failures'] == expected['delivered_partial_coverage_refusal'] == 1
    assert json.loads((tmp_path/'results.json').read_text())['arms']['engine']['technical_outcomes'] == expected
    assert json.loads((tmp_path/'arms/engine/results.json').read_text())['technical_outcomes'] == expected
    assert 'Strict technical failures' in (tmp_path/'arms/engine/results.md').read_text()
    assert row == before and row['outcome'] == 'failed'
