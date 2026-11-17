"""New Pipeline result shapes retain the existing value-segment display path."""
from copy import deepcopy

import pytest


def result():
    return dict(kind='analysis', handle='analysis-handle', row_count=1,
        columns=[{'name': 'value', 'unit_code': 'MIO_PKM', 'data_type': 'decimal'},
                 {'name': 'rank', 'unit_code': '1', 'data_type': 'decimal'}],
        render_tables=dict(pipeline_sha256='a'*64, label='Rail passenger-kilometres',
            source_metadata={'value_field': 'value'}, calculation={'step': 1, 'pipeline_sha256': 'a'*64}),
        data=[dict(row_id='row-at', values={'geo': 'AT', 'period': '2025', 'value': '123', 'rank': '4'},
            cells={'value': dict(value='123', value_status='provisional', cell_flags=[], flags=[], missing_reason=None),
                   'rank': dict(value='4', value_status='provisional', cell_flags=['derived'], flags=[], missing_reason=None)},
            evidence_ids=['capture-at'])])


@pytest.mark.parametrize('field', ['value', 'rank'])
def test_pipeline_claims_are_bound_single_value_segments(field):
    from railway_engine.runtime.routing.checks import claim_template
    from railway_engine.api.stream.display import resolve_display
    saved = result(); row = saved['data'][0]
    template = claim_template(saved, row, field)
    assert template.count('{v1}') == 1
    assert 'AT' in template and '2025' in template and 'Rail passenger-kilometres' in template
    assert 'provisional' in template
    claim = dict(id='focus-at-'+field, text=template.replace('{v1}', row['values'][field]),
        value_refs=[dict(ref='v1', handle=saved['handle'], row_id=row['row_id'], column=field)],
        quote_refs=[], evidence_ids=row['evidence_ids'])
    display = resolve_display({'claims': [claim]}, lambda handle: saved)
    segment = next(x for x in display['claims'][0]['segments'] if x['kind'] == 'value')
    assert segment['text'] == row['cells'][field]['value']
    assert segment['evidence_ids'] == ['capture-at']


@pytest.mark.parametrize('damage', ['unknown_field', 'missing', 'different_value', 'different_evidence'])
def test_pipeline_claims_reject_unbound_numbers_and_evidence(damage):
    from railway_engine.runtime.routing.checks import claim_template
    from railway_engine.api.stream.display import resolve_display
    saved = result(); row = saved['data'][0]
    if damage == 'unknown_field':
        with pytest.raises(ValueError): claim_template(saved, row, 'unavailable')
        return
    if damage == 'missing':
        row['cells']['rank']['value'] = row['values']['rank'] = None
        with pytest.raises(ValueError): claim_template(saved, row, 'rank')
        return
    claim = dict(id='rank-at', text=claim_template(saved, row, 'rank').replace('{v1}', '4'),
        value_refs=[dict(ref='v1', handle=saved['handle'], row_id=row['row_id'], column='rank')],
        quote_refs=[], evidence_ids=deepcopy(row['evidence_ids']))
    if damage == 'different_value': claim['text'] = claim['text'].replace('4', '999999')
    if damage == 'different_evidence': claim['evidence_ids'] = ['foreign']
    with pytest.raises(ValueError): resolve_display({'claims': [claim]}, lambda handle: saved)
