"""Independent values, missingness and provenance for newly expressible requests."""
from fractions import Fraction
import pytest

from railway_engine.calculations import CalculationError
from .helpers import cell
from .test_arithmetic import trusted, execute, values


@pytest.mark.parametrize('fn,want', [('sum','10'),('count','3'),('min','2'),('max','5'),('median','3')])
def test_time_statistics_keep_country_and_all_input_evidence(calc,fn,want):
    source=trusted([('A','2010','2'),('A','2011','3'),('A','2012','5')])
    result=execute(calc,'aggregate',source,fn=fn,across='time',missing='complete')
    assert values(result)==[want]
    row=result['table'][0]
    assert row['values']['geo']=='A'
    assert len({e['record_id'] for e in result['cell_lineage'][row['row_id']]['value']})==3
    if fn in ('min','max'):
        assert row['values']['extreme_periods']==('2010' if fn=='min' else '2012')


def test_time_sum_requires_every_period_but_count_and_extrema_use_available_cells(calc):
    source=trusted([('A','2010','7'),('A','2011',None),('A','2012','7')])
    assert values(execute(calc,'aggregate',source,fn='sum',across='time',missing='complete'))==[None]
    assert values(execute(calc,'aggregate',source,fn='count',across='time',missing='available'))==['2']
    result=execute(calc,'aggregate',source,fn='min',across='time',missing='available')
    assert values(result)==['7']
    assert result['table'][0]['values']['extreme_periods']=='2010, 2012'
    source.table.pop(1); source.row_lineage.pop('s-1')
    assert values(execute(calc,'aggregate',source,fn='sum',across='time',missing='complete'))==[None]


@pytest.mark.parametrize('damage', ['stock','available_sum'])
def test_time_sum_rejects_nonadditive_or_incomplete_policy(calc,damage):
    source=trusted([('A','2010','7')])
    if damage=='stock': source.columns[-1].update(measure_kind='stock',time_rollup='last')
    with pytest.raises(CalculationError):
        execute(calc,'aggregate',source,fn='sum',across='time',missing='available' if damage=='available_sum' else 'complete')


def test_reviewed_mass_scale_is_exact_and_preserves_status_and_lineage(calc):
    source=trusted([('A','2010',cell('9007199254740993.123','provisional')),('A','2011',None)])
    source.columns[-1].update(unit_code='THS_T',unit_dimension='mass',scale_to_base='1000')
    result=execute(calc,'unit_scale',source,unit='MIO_T')
    assert Fraction(values(result)[0])==Fraction('9007199254740993.123')/1000
    assert values(result)[1] is None
    row=result['table'][0]
    assert row['cells']['value']['value_status']=='provisional'
    assert result['cell_lineage'][row['row_id']]['value'][0]['record_id']==source.row_lineage['s-0'][0]['record_id']
    assert result['columns'][-1]['unit_code']=='MIO_T'
    source.columns[-1]['unit_dimension']='distance'
    with pytest.raises(CalculationError,match='reviewed compatible'):
        execute(calc,'unit_scale',source,unit='MIO_T')
