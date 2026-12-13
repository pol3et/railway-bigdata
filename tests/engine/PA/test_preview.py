"""Approval binds the full change even when the displayed table is bounded."""
from copy import deepcopy

from railway_engine.approvals import preview_change


def test_preview_names_before_after_and_binds_rows_beyond_preview():
    before = dict(title='Passengers', version=1, view={'preset': 'line'}, steps=[], annotations=[])
    after = deepcopy(before)
    after['annotations'] = [{'text': 'A proposed note'}]
    rows = [{'values': {'value': str(n)}} for n in range(30)]
    first = preview_change(before, after, {'table': rows}, 'Add note')
    changed = deepcopy(rows)
    changed[-1]['values']['value'] = '999'
    second = preview_change(before, after, {'table': changed}, 'Add note')
    assert first['before']['annotations'] == []
    assert first['after']['annotations'] == after['annotations']
    assert first['row_count'] == 30
    assert len(first['rows']) == 20
    assert first['sha256'] != second['sha256']
    assert first == preview_change(before, after, {'table': rows}, 'Add note')


def test_execution_timing_is_not_part_of_the_accepted_change():
    before = dict(title='Passengers', version=1, view={}, steps=[], annotations=[])
    first = preview_change(before, before, {'table': [], 'durations_ms': {'execute': 1}}, 'No data change')
    second = preview_change(before, before, {'table': [], 'durations_ms': {'execute': 20}}, 'No data change')
    assert first['sha256'] == second['sha256']
