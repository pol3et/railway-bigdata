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


def test_preview_summarizes_full_scope_even_when_rows_are_truncated():
    before = dict(title='Passengers', version=1, view={'preset': 'line'}, steps=[], annotations=[])
    rows = [{'values': {'geo': geo, 'period': str(year), 'value': str(year)}}
            for geo in ('CZ', 'DE') for year in range(2000, 2025)]
    preview = preview_change(before, before, {'table': rows}, 'Change scope', {'table': rows[:25]})
    assert preview['before_scope'] == dict(series=['CZ'], period_from='2000', period_to='2024')
    assert preview['after_scope'] == dict(series=['CZ', 'DE'], period_from='2000', period_to='2024')
    assert len(preview['rows']) == 20


def test_legacy_pending_proposal_hash_remains_reproducible():
    from railway_engine.widgets.versions.patches import digest
    before = dict(title='Passengers', version=1, view={}, steps=[], annotations=[])
    execution = {'table': []}
    preview = preview_change(before, before, execution, 'Old pending edit', include_scope=False)
    body = {k:v for k,v in preview.items() if k!='sha256'}
    assert 'before_scope' not in preview and 'after_scope' not in preview
    assert preview['sha256'] == digest([before, before, execution, body])
