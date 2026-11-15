"""Hand oracles: spike 02/13/14/15/24/25/38 and additional frozen-cut guards."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path

import pytest
from helpers import analyze_args, append, cell, index, source, uid, values


def refuse(calc, code, steps, sources):
    from railway_engine.calculations import CalculationError
    with pytest.raises(CalculationError) as error:
        calc.execute(steps, sources)
    assert error.value.code == code
    assert error.value.as_dict()['ok'] is False
    return error.value


def test_index_missing_zero_estimated_base(calc):
    for base, code in [(None, 'BASE_MISSING'), ('0', 'BASE_ZERO')]:
        s = source([('A','2010',base), ('A','2023','30')])
        refuse(calc, code, [index()], {'s': s})
    refuse(calc, 'BASE_MISSING', [index()], {'s': source([('A','2011','20')])})
    result = calc.execute([index()], {'s': source([('A','2010',cell('20','estimated_publisher')), ('A','2023','30')])})
    assert values(result) == ['100', '150']
    assert [r['cells']['indexed']['value_status'] for r in result['table']] == ['estimated_publisher'] * 2


def test_append_compatible_and_duplicate_keys(calc):
    s, r = source([('A','2010','10')]), source([('A','2023','20')], source_id='r')
    before = deepcopy(s.table)
    result = calc.execute([append()], {'s': s, 'r': r})
    assert values(result, 'value') == ['10','20']
    assert [row['values']['source_id'] for row in result['table']] == ['s','r']
    assert s.table == before
    assert result['row_lineage']['r-0'] == r.row_lineage['r-0']
    refuse(calc, 'DUPLICATE_KEYS', [append()], {'s': s, 'r': source([('A','2010','20')], source_id='r')})


@pytest.mark.parametrize('field,value,code', [('definition_id','other','DEFINITION_DIFFERS'), ('metric_id','other','DEFINITION_DIFFERS'), ('frequency','Q','DEFINITION_DIFFERS'), ('unit_code','km','UNITS_DIFFER'), ('scale_to_base','1000','UNITS_DIFFER'), ('adjustment','seasonal','DEFINITION_DIFFERS'), ('price_basis','constant','DEFINITION_DIFFERS')])
def test_definition_and_unit_mismatch(calc, field, value, code):
    r = source([('B','2010','20')], source_id='r')
    if field in ('definition_id','metric_id','frequency'):
        setattr(r, field, value)
    else:
        r.columns[-1][field] = value
    refuse(calc, code, [append()], {'s': source(), 'r': r})


def test_weakest_status_and_flags(calc):
    points = [('A','2010',cell('20','provisional',raw=['p'])),
              ('A','2015',cell('25',flags=['break'],raw=['b'])),
              ('A','2023',cell('30','estimated_publisher',raw=['e']))]
    result = calc.execute([index()], {'s': source(points)})
    end = result['table'][-1]['cells']['indexed']
    assert end['value_status'] == 'estimated_publisher'
    assert end['cell_flags'] == ['break','derived']
    assert end['flags'] == ['e','p']
    assert any(d['code'] == 'MIXED_STATUSES' for d in result['diagnostics'])


@pytest.mark.parametrize('unsafe', [0.1, float('nan'), float('inf'), Decimal('0.1'), 'NaN', '1e2'])
def test_decimal_no_float_boundary(calc, unsafe):
    refuse(calc, 'DECIMAL_COERCION', [index()], {'s': source([('A','2010','20'), ('A','2023',unsafe)])})


@pytest.mark.parametrize('target,base,scale,want', [
    ('1','6','100','16.666666666667'), ('1','8','0.000000000004','0.000000000001'),
    ('-1','8','0.000000000004','-0.000000000001'),
    ('90071992547409.93','2','1','45035996273704.965'),
    ('1','200000000000001','100','0'),
    ('1','199999999999999','100','0.000000000001'),
])
def test_round_half_away_at_twelve_places(calc, target, base, scale, want):
    result = calc.execute([index(scale=scale)], {'s': source([('A','2010',base), ('A','2023',target)])})
    assert values(result)[1] == want


def test_exact_difference_beyond_binary_and_decimal_context(calc):
    s = source([('A','2010','9007199254740993.0000000000001'), ('A','2023','9007199254740995.0000000000002')])
    result = calc.analyze(s, analyze_args('difference'))
    assert result['rows'][0]['cells']['difference']['value'] == '2.0000000000001'


def test_endpoint_missing_no_nearest_substitute(calc):
    s = source([('HU','2010','7653'), ('HU','2014','7710'), ('HU','2023',None), ('AT','2010','10263'), ('AT','2023','14435')])
    result = calc.analyze(s, analyze_args())
    assert len(result['rows']) == 1
    assert result['rows'][0]['cells']['percent_change']['value'] == '40.650881808438'
    assert result['refused'][0]['series'] == {'geo':'HU'}
    assert result['refused'][0]['reason'] == 'ENDPOINT_MISSING'
    assert result['rows'][0]['input_row_ids'] == ['s-3','s-4']


def test_transitive_value_and_base_lineage(calc):
    s = source([('A','2010','20'), ('A','2015','25'), ('A','2023','30')])
    result = calc.execute([index(), index('j', field='indexed', base_period='2015', **{'as':'reindexed'})], {'s':s})
    assert values(result,'reindexed') == ['80','100','120']
    lineage = {(r['record_id'],r['role'],r['step_id']) for r in result['row_lineage']['s-2']}
    assert (uid('s-2'),'value','i') in lineage
    assert (uid('s-0'),'base','i') in lineage
    assert (uid('s-1'),'base','j') in lineage
    assert (uid('s-0'),'base','j') in lineage
    assert set(result['table'][-1]['evidence_ids']) == {uid('evidence-s-0'),uid('evidence-s-1'),uid('evidence-s-2')}


def test_summary_equals_analyze(calc):
    s = source([('HU','2010','7653'), ('HU','2014','7710'), ('HU','2023',None), ('AT','2010','10263'), ('AT','2023','14435')])
    summary = calc.summary(s, from_period='2010', to_period='2023')
    assert summary['percent_change'] == calc.analyze(s, analyze_args())
    assert summary['difference'] == calc.analyze(s, analyze_args('difference'))
    hu = next(r for r in summary['series'] if r['series']=={'geo':'HU'})
    assert hu['first']['period'] == '2010'
    assert hu['last']['period'] == '2023' and hu['last']['cell']['value'] is None
    assert (hu['observed'],hu['expected'],hu['missing']) == (2,14,12)


def test_unchanged_gap_survives_append_index(calc):
    s = source([('A','2010','20'), ('A','2015',cell(None,reason='not_observed',raw=[':']))])
    r = source([('B','2010','40'), ('B','2015',cell(None,reason='suppressed',raw=['c']))],source_id='r')
    result = calc.execute([append(),index()], {'s':s,'r':r})
    assert result['table'][1]['cells']['indexed'] == s.table[1]['cells']['value']
    assert result['table'][3]['cells']['indexed'] == r.table[1]['cells']['value']


def test_partial_endpoint_and_zero_base_refused_per_series(calc):
    s = source([('A','2010','0'),('A','2023','2'),('B','2010','1'),('B','2023',cell('2',flags=['partial']))])
    result = calc.analyze(s,analyze_args())
    assert result['rows'] == []
    assert {r['reason'] for r in result['refused']} == {'BASE_ZERO','PARTIAL_ENDPOINT'}


def test_closed_steps_and_no_deferred_widget_operations(calc):
    refuse(calc,'UNSUPPORTED_FEATURE',[{'id':'x','op':'change'}],{'s':source()})
    refuse(calc,'INVALID_ARGUMENT',[index(extra='SELECT 1')],{'s':source()})
    refuse(calc,'COLUMN_NOT_AT_POSITION',[index(field='value); DROP TABLE core.record;--')],{'s':source()})
    refuse(calc,'AMBIGUOUS_AVERAGE',[index(field='average')],{'s':source()})


def test_stable_hashes_and_frozen_execution_schema(calc):
    from railway_engine.calculations import result_hashes
    from jsonschema import Draft202012Validator, FormatChecker
    from referencing import Registry, Resource
    root = Path(__file__).resolve().parents[3]
    schemas = [json.loads(p.read_text()) for p in (root/'contracts/schema').glob('*.json')]
    registry = Registry().with_resources((s['$id'],Resource.from_contents(s)) for s in schemas)
    schema = next(s for s in schemas if s['title']=='ExecutionResult')
    first = calc.execute([index()],{'s':source()})
    Draft202012Validator(schema,registry=registry,format_checker=FormatChecker()).validate(first)
    second = calc.execute([index()],{'s':source()})
    assert result_hashes(first) == result_hashes(second)
    second['durations_ms'] = {'i':999}
    assert result_hashes(first) == result_hashes(second)
    second['table'][0]['cells']['indexed']['value'] = '101'
    assert result_hashes(first)['value_hash'] != result_hashes(second)['value_hash']


def test_real_postgres_role_temp_cleanup_and_run_op(calc, connection):
    table, lineage, diagnostics = calc.run_op('rescale.index_base',[source()], index())
    assert table[-1]['cells']['indexed']['value'] == '150'
    assert uid('s-0') in {x['record_id'] for x in lineage['s-1']}
    assert connection.execute("SELECT count(*) FROM pg_class WHERE relnamespace=pg_my_temp_schema()").fetchone()[0] == 0
    assert connection.execute("SELECT has_table_privilege(current_user,'core.record','SELECT')").fetchone()[0] is False
