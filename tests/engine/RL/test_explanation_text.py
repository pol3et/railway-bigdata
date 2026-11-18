"""Display changes must retain exact, checked cell and calculation references."""
import asyncio
from copy import deepcopy

import pytest

from railway_engine.api.stream.explanation_display import resolve_explanation_display
from .explanation_fixtures import exercise, document


@pytest.mark.parametrize('points,expected', [
    (None, "Austria's rail freight tonnes fell from 121,579 thousand tonnes in 2008 to 98,887 in 2009: −22,692 thousand tonnes (−18.7%)."),
    ([('AT', '2008', '10000'), ('AT', '2009', '12500')],
     "Austria's rail freight tonnes rose from 10,000 thousand tonnes in 2008 to 12,500 in 2009: +2,500 thousand tonnes (+25.0%)."),
    ([('AT', '2008', '0'), ('AT', '2009', '10')],
     "Austria's rail freight tonnes rose from 0 thousand tonnes in 2008 to 10 in 2009: +10 thousand tonnes (percentage unavailable)."),
])
def test_formatted_change_retains_exact_refs(db, points, expected):
    ports, _, answer = asyncio.run(exercise(db, points=points))
    original = deepcopy(answer)
    display = resolve_explanation_display(answer, ports.results.__getitem__, None, {}, None)
    segments = [s for claim in display['claims'] for s in claim['segments']]
    assert ''.join(s['text'] for s in segments) == expected
    chips = [s for s in segments if s['kind'] == 'value']
    assert len(chips) == len(answer['claims'])
    for chip, claim in zip(chips, answer['claims']):
        assert chip['ref'] == claim['value_refs'][0]
        assert chip['evidence_ids'] == claim['evidence_ids']
        ref = chip['ref']
        result = ports.results[ref['handle']]
        row = next(r for r in result['data'] if r['row_id'] == ref['row_id'])
        assert chip['cell'] == row['cells'][ref['column']]
        if ref['column'] != 'value': assert chip['calculation'] == result['render_tables']['calculation']
    assert answer == original


def test_missing_baseline_uses_plain_words_without_claiming_search(db):
    _, _, answer = asyncio.run(exercise(db, points=[('AT', '2007', '121579'), ('AT', '2009', '98887')]))
    detail, technical = answer['coverage'][0]['detail'].split('\n\nSearch details:\n')
    assert 'Austria' in detail and '2008' in detail and '2009' in detail
    assert 'THS_T' not in detail and 'rail.freight_tonnes' not in detail
    assert 'We searched' not in detail and not answer['claims']
    assert 'THS_T' in technical and 'eurostat.rail_go_total.ths_t' in technical


def test_operator_context_and_search_scope_are_readable(db):
    operator = document('Austria operator freight fell in 2009 because industrial orders declined.')
    ports, _, answer = asyncio.run(exercise(db, [operator]))
    detail, technical = answer['coverage'][0]['detail'].split('\n\nSearch details:\n')
    assert 'Austria, rail freight tonnes, 2008–2010' in detail
    assert 'English, German and Hungarian' in detail
    assert 'Operator reports describe individual operators' in detail
    assert 'national change' in detail and 'Austria freight 2009' in technical
    assert answer['coverage'][0]['state'] == 'insufficient_evidence'
    assert ports.model_calls == 0


@pytest.mark.parametrize('state,words', [
    ('not_covered', 'We do not hold reports or news'),
    ('not_observed', 'None explains this change.'),
    ('source_failed', 'could not finish reading'),
    ('insufficient_evidence', 'not enough to explain this change'),
])
def test_four_coverage_outcomes_keep_distinct_meanings(state, words):
    from railway_engine.runtime.loop.explanation_checks import honest_coverage
    from railway_engine.skills.explain_change.legacy import Subject
    subject = Subject('rail.freight_tonnes', 'AT', 'native', 'A', None, 'THS_T')
    coverage = honest_coverage('fall', state, 'Scope: AT', subject=subject,
                               baseline='2008', target='2009', label='Rail freight tonnes')
    detail = coverage['detail'].split('\n\nSearch details:\n')[0]
    assert words in detail and coverage['state'] == state
