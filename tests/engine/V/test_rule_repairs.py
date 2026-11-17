"""Real numerical execution of host-checked alternatives; synthetic inputs."""
from copy import deepcopy

import pytest

from railway_engine.ask.compile import apply_patch
from railway_engine.ask.execute import execute_pipeline, check_results
from railway_engine.rules.options import options_from_violation
from tests.engine.AP.fixtures import ask, snapshot, Q2
from tests.engine.AP.remaining_fixtures import normalized, future, combined
from tests.engine.AP.safeguard_fixtures import compile_value
from tests.engine.AP.test_forbidden_totals import total_ask
from tests.engine.AP.test_safeguards import violations


@pytest.mark.parametrize('case', ['per_capita','per_km','future','future_set','future_step','total','combined'])
def test_every_offered_repair_executes_with_citations_and_usable_requested_output(connection, case):
    if case in ('per_capita','per_km'):
        value, question = normalized(case)
    elif case == 'total':
        value, question = total_ask(), Q2
    elif case == 'combined':
        value, question = combined()
    else:
        value, question = future(step=case=='future_step', cohort=case=='future_set')
    data = snapshot()
    offers = [o for v in violations(value, data, question=question) for o in options_from_violation(v)]
    assert offers
    for offer in offers:
        plan = compile_value(apply_patch(value, offer.patch), data, question=question, _options=False)
        assert offer.pipeline_sha256 == plan.sha256
        answer = execute_pipeline(plan, data, connection)
        check_results(plan, answer, data)
        assert answer['citations'] and answer['not_applied']
        assert offer.coverage.snapshot_sha256 == plan.snapshot_sha256
        assert offer.coverage.observed_cells == plan.coverage['observed']
        if offer.generator == 'rank_absolute':
            displayed = answer['steps'][-1]['table']
            assert offer.coverage.output_cells == len(displayed)
            assert offer.coverage.usable_output_cells == sum(row['cells']['value']['value'] is not None for row in displayed)
        for output in plan.outputs:
            results = answer['sources'] if output['show'] == 'series' else [answer['steps'][output['step']]]
            for result in results:
                assert any(cell['value'] is not None for row in result['table'] for cell in row['cells'].values())
                for row in result['table']:
                    for field, cell in row['cells'].items():
                        if cell['value'] is None:
                            assert cell['missing_reason']
                        else:
                            assert result['cell_lineage'][row['row_id']][field]
        if case in ('per_capita','per_km'):
            assert plan.ask['normalization'] is None
            source = answer['sources'][0]
            first = next(row for row in source['table'] if row['values']['geo']=='AT')
            expected = next(o['value_num'] for s in data['series'] for o in data['observations']
                            if s['id']==o['series_id'] and s['dimensions']['geo']=='AT'
                            and o['period_key']==first['values']['period'])
            assert first['cells']['value']['value'] == expected


def test_absent_historical_row_remains_an_empty_cell_with_a_reason(connection):
    value, data = ask(), snapshot()
    ids = {s['id'] for s in data['series'] if s['dimensions']['geo']=='HU'}
    data['observations'] = [o for o in data['observations'] if not (o['series_id'] in ids and o['period_key']=='2012')]
    plan = compile_value(value, data)
    answer = execute_pipeline(plan, data, connection)
    row = next(r for r in answer['sources'][0]['table'] if r['values']['geo']=='HU' and r['values']['period']=='2012')
    assert row['cells']['value']['value'] is None
    assert row['cells']['value']['missing_reason'] == 'not_observed'
    assert answer['status'] == 'partial'
