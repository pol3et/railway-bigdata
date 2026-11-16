from copy import deepcopy
import pytest
from railway_engine.calculations import CalculationError
from .fixtures import source, cell


def lookup(*args, **kwargs):
    from railway_engine.calculations import core
    assert hasattr(core, 'lookup'), 'native lookup helper is absent'
    return core.lookup(*args, **kwargs)


@pytest.mark.parametrize('value', ['123.450', '0', '99999999999999999999999.000000000001',
    cell('1.20', 'provisional', flags=['break']), cell('2', 'estimated_publisher'),
    *[cell(None, reason=r) for r in ['suppressed','not_observed','not_applicable','not_covered','not_yet_published','incomplete_period','not_known_at_date','below_coverage_floor','source_failed','outside_span','undefined_calculation','undefined_precision']]])
def test_lookup_exact_native_copy(value):
    original = source([('AT', '2014', value)])
    before = deepcopy(original)
    row = lookup(original, geo='AT', period='2014')
    assert row == before.table[0] and row is not original.table[0]
    row['values']['value'] = 'changed'
    assert original == before


def test_lookup_quarter():
    original = source([('HU', '2023-Q2', '12.00')], frequency='Q')
    assert lookup(original, geo='HU', period='2023-Q2') == original.table[0]


@pytest.mark.parametrize('damage', ['empty','duplicate','wrong_geo','wrong_period','bad_period','float','nan','lineage','filled','chart','derived','key'])
def test_lookup_rejects(damage):
    original = source([('AT', '2014', '123.450')])
    if damage == 'empty': original.table=[]; original.row_lineage={}
    if damage == 'duplicate': original.table.append(deepcopy(original.table[0]))
    if damage == 'wrong_geo': original.table[0]['values']['geo']='HU'
    if damage == 'wrong_period': original.table[0]['values']['period']='2013'
    if damage == 'bad_period': original.table[0]['values']['period']='2014suffix'
    if damage in ('float','nan'):
        value = 123.45 if damage == 'float' else 'NaN'
        original.table[0]['values']['value']=value
        original.table[0]['cells']['value']['value']=value
    if damage == 'lineage': original.row_lineage={}
    if damage in ('filled','chart'): original.table[0]['cells']['value']['value_status']='filled' if damage=='filled' else 'estimated_chart_read'
    if damage == 'derived': original.table[0]['cells']['value']['cell_flags']=['derived']
    if damage == 'key': original.row_key=('geo','period','source_id')
    with pytest.raises(CalculationError): lookup(original, geo='AT', period='2014')


def test_lookup_invalid_missing_reason_rejected():
    with pytest.raises(CalculationError):
        lookup(source([('AT', '2014', cell(None, reason='insufficient_evidence'))]), geo='AT', period='2014')
