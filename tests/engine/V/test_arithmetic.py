"""Synthetic independent arithmetic oracles; no publisher quality claims."""
from copy import deepcopy
from decimal import Decimal, localcontext
from fractions import Fraction

import pytest

from railway_engine.calculations import CalculationError
from .helpers import source, cell


def trusted(points=(), **kw):
    s = source(list(points), **kw)
    s.publisher_id = 'synthetic-publisher'
    s.binding_version_id = 'synthetic-binding'
    s.dataset_id = 'synthetic-table'
    s.columns[-1].update(time_rollup='sum',additive_axes=['time'])
    return s


def execute(calc, op, sources, **params):
    from railway_engine.calculations.arithmetic import facts_for_sources
    inputs = sources if isinstance(sources, list) else [sources]
    facts = facts_for_sources(op, tuple(inputs), expected_geos=('A', 'B', 'C', 'D') if op == 'aggregate' else (),
                              memberships=(('EU', ('A', 'B')),) if op == 'share' else ())
    return calc.execute_operation(op, sources, {'id': 'arith', **params}, facts=facts)


def values(result):
    return [r['cells']['value']['value'] for r in result['table']]


@pytest.mark.parametrize('op,expected', [('geo_difference', '30'), ('ratio', '1.333333333333')])
def test_binary_normal(calc, op, expected):
    s = trusted([('A', '2020', '120'), ('B', '2020', cell('90', 'provisional'))])
    result = execute(calc, op, [s, s], left={'geo': 'A'}, right={'geo': 'B'})
    assert values(result) == [expected]
    row = result['table'][0]
    assert row['values']['geo_left'] == 'A' and row['values']['geo_right'] == 'B'
    assert row['cells']['value']['value_status'] == 'provisional'
    assert len({e['record_id'] for e in result['cell_lineage'][row['row_id']]['value']}) == 2


def test_published_share(calc):
    s = trusted([('A', '2020', '25'), ('EU', '2020', '100')])
    result = execute(calc, 'share', [s, s], left={'geo': 'A'}, right={'geo': 'EU'})
    assert values(result) == ['25']
    assert result['columns'][-1]['unit_code'] == 'percent'
    bad = deepcopy(s)
    bad.table[-1]['cells']['value']['cell_flags'] = ['derived']
    with pytest.raises(CalculationError):
        execute(calc, 'share', [bad, bad], left={'geo': 'A'}, right={'geo': 'EU'})


@pytest.mark.parametrize('op', ['ratio', 'share', 'geo_difference'])
@pytest.mark.parametrize('bad', [None, '0'])
def test_binary_missing_zero(calc, op, bad):
    s = trusted([('A', '2020', '25'), ('EU' if op == 'share' else 'B', '2020', bad)])
    result = execute(calc, op, [s, s], left={'geo': 'A'}, right={'geo': 'EU' if op == 'share' else 'B'})
    assert values(result) == (['25'] if op == 'geo_difference' and bad == '0' else [None])
    if values(result) == [None]:
        assert result['table'][0]['cells']['value']['missing_reason']


def test_cagr_oracle(calc):
    s = trusted([('A', '2019', '100'), ('A', '2020', '110'), ('A', '2021', '121')])
    result = execute(calc, 'cagr', s, **{'from': '2019', 'to': '2021', 'by': 'geo', 'basis': 'year'})
    with localcontext() as ctx:
        ctx.prec = 80
        expected = (ctx.power(Decimal('1.21'), Decimal('0.5')) - 1) * 100
    assert abs(Decimal(values(result)[0]) - expected) <= Decimal('0.000000000001')
    assert any(d['code'] == 'APPROXIMATE_CAGR' for d in result['diagnostics'])


@pytest.mark.parametrize('start,end', [('0', '121'), ('-100', '121'), ('100', '0'), (None, '121')])
def test_cagr_domain(calc, start, end):
    s = trusted([('A', '2019', start), ('A', '2021', end)])
    assert values(execute(calc, 'cagr', s, **{'from':'2019','to':'2021','by':'geo','basis':'year'})) == [None]


@pytest.mark.parametrize('fn,want', [('sum', '6'), ('mean', '2')])
def test_window_complete_and_holes(calc, fn, want):
    s = trusted([('A', '2019', '1'), ('A', '2020', '2'), ('A', '2021', '3')])
    result = execute(calc, 'window', s, fn=fn, size=3, missing='complete')
    assert values(result) == [None, None, want]
    assert len(result['cell_lineage'][result['table'][-1]['row_id']]['value']) >= 3
    s.table.pop(1)
    s.row_lineage.pop('s-1')
    assert values(execute(calc, 'window', s, fn=fn, size=3, missing='complete')) == [None, None]


def test_rollup_exact_and_incomplete(calc):
    s = trusted([('A', f'2020-Q{i}', str(i)) for i in range(1, 5)], frequency='Q')
    s.columns[-1].update(time_rollup='sum', additive_axes=['time'])
    result = execute(calc, 'roll_up', s, to='A', fn='sum', missing='complete')
    assert values(result) == ['10']
    assert result['table'][0]['values']['period'] == '2020'
    assert any('four published quarters' in d['message'] for d in result['diagnostics'])
    s.table.pop()
    s.row_lineage.pop('s-3')
    assert values(execute(calc, 'roll_up', s, to='A', fn='sum', missing='complete')) == [None]


@pytest.mark.parametrize('fn,want', [('median','4'),('mean','4'),('min','1'),('max','7'),('count','4')])
def test_statistics_and_coverage(calc, fn, want):
    s = trusted([(g, '2020', v) for g,v in zip('ABCD', ['1','3','5','7'])])
    result = execute(calc, 'aggregate', s, fn=fn, across='geo', missing='available')
    assert values(result) == [want]
    assert 'scope' in result['table'][0]['values']
    assert any('not a' in d['message'] for d in result['diagnostics'])
    assert len({e['record_id'] for e in result['cell_lineage'][result['table'][0]['row_id']]['value']}) == 4


def test_statistics_floor_and_all_missing(calc):
    for points in [[('A','2020','1'),('B','2020','2')], [('A','2020',None)]]:
        result = execute(calc, 'aggregate', trusted(points), fn='count', across='geo', missing='available')
        assert values(result) == [None]


def test_filter_sort_preserves_cells_and_discloses(calc):
    s = trusted([('A','2020','3'),('B','2020','1'),('C','2020','2'),('D','2020',None)])
    result = execute(calc, 'filter', s, field='value', cmp='gt', values=['1'], origin={'heard': 'above one'})
    assert values(result) == ['3','2']
    assert any(d['code'] == 'FILTERED_ROWS' and d['affected_count'] == 2 for d in result['diagnostics'])
    result = execute(calc, 'sort', s, field='value', order='asc')
    assert values(result) == ['1','2','3',None]
    assert result['cell_lineage'][result['table'][0]['row_id']]['value'] == s.row_lineage['s-1']


CASES = [
    ('geo_difference', {'left':{'geo':'A'},'right':{'geo':'B'}}),
    ('ratio', {'left':{'geo':'A'},'right':{'geo':'B'}}),
    ('share', {'left':{'geo':'A'},'right':{'geo':'EU'}}),
    ('cagr', {'from':'2019','to':'2021','by':'geo','basis':'year'}),
    ('window', {'fn':'mean','size':3,'missing':'complete'}),
    ('roll_up', {'to':'A','fn':'sum','missing':'complete'}),
    ('filter', {'field':'value','cmp':'gt','values':['1'],'origin':{'heard':'one'}}),
    ('sort', {'field':'value','order':'asc'}),
    ('aggregate', {'fn':'median','across':'geo','missing':'available'}),
]


@pytest.mark.parametrize('op,params', CASES)
def test_empty(calc, op, params):
    s = trusted([], frequency='Q' if op == 'roll_up' else 'A')
    s.columns[-1].update(time_rollup='sum', additive_axes=['time'])
    result = execute(calc, op, [s,s] if op in ('ratio','share','geo_difference') else s, **params)
    assert result['table'] == []


@pytest.mark.parametrize('op,params', CASES)
def test_duplicates_and_untrusted_metadata_refused(calc, op, params):
    period = '2020-Q1' if op == 'roll_up' else '2020'
    s = trusted([('A',period,'1'),('A',period,'2')], frequency='Q' if op == 'roll_up' else 'A')
    with pytest.raises(CalculationError):
        execute(calc, op, [s,s] if op in ('ratio','share','geo_difference') else s, **params)
    s = trusted([('A',period,'1')], frequency=s.frequency)
    s.publisher_id = None
    with pytest.raises(CalculationError):
        execute(calc, op, [s,s] if op in ('ratio','share','geo_difference') else s, **params)


def test_mixed_units_and_facts_tampering_refused(calc):
    from railway_engine.calculations.arithmetic import facts_for_sources
    a, b = trusted([('A','2020','1')]), trusted([('B','2020','2')], source_id='r')
    facts = facts_for_sources('ratio', (a,b))
    b.columns[-1]['unit_code'] = 'other'
    with pytest.raises(CalculationError):
        calc.execute_operation('ratio', [a,b], {'id':'x','left':{'geo':'A'},'right':{'geo':'B'}}, facts=facts)


def test_exact_rational_and_wide_difference(calc):
    for numerator,denominator in [('1','6'),('-1','8'),('9007199254740993.0000000000001','2')]:
        a,b=trusted([('A','2020',numerator)]),trusted([('A','2020',denominator)],source_id='r')
        result=execute(calc,'ratio',[a,b],left={'geo':None},right={'geo':None})
        f=Fraction(numerator)/Fraction(denominator)
        q,rem=divmod(abs(f.numerator)*10**12,f.denominator)
        expected=Fraction((q+(2*rem>=f.denominator))*(-1 if f<0 else 1),10**12)
        assert Fraction(values(result)[0]) == expected


def test_cagr_break_context_and_transitive_window_lineage(calc):
    s=trusted([('A','2019','100'),('A','2020',cell('110',flags=['break'])),('A','2021','121')])
    result=execute(calc,'cagr',s,**{'from':'2019','to':'2021','by':'geo','basis':'year'})
    assert values(result)==[None]
    assert len({e['record_id'] for e in result['row_lineage'][result['table'][0]['row_id']]})==3
    s=trusted([('A','2019','1'),('A','2020','2'),('A','2021','3')])
    result=execute(calc,'window',s,fn='mean',size=2,missing='complete')
    s=s.with_result(result)
    result=execute(calc,'window',s,fn='mean',size=2,missing='complete')
    edges=result['cell_lineage'][result['table'][-1]['row_id']]['value']
    assert len({e['record_id'] for e in edges})==3


def test_aggregate_partial_has_frozen_group_proof(calc):
    from railway_engine.calculations.arithmetic import facts_for_sources, run
    s=trusted([('A','2020','1'),('B','2020','3'),('C','2020','5'),('D','2020',None)])
    s.cell_lineage={r['row_id']:{'value':s.row_lineage[r['row_id']]} for r in s.table}
    facts=facts_for_sources('aggregate',(s,),expected_geos=tuple('ABCD'))
    output,_=run('aggregate',(s,),{'id':'a','fn':'median','across':'geo'},calc._engine,facts=facts)
    assert output.table[0]['cells']['value']['value']=='3'
    assert 'partial' in output.table[0]['cells']['value']['cell_flags']
    assert output.group_proofs


def test_window_sum_refuses_nonadditive_stock(calc):
    s=trusted([('A','2020','1'),('A','2021','2')])
    s.columns[-1].update(measure_kind='stock',time_rollup='last',additive_axes=[])
    with pytest.raises(CalculationError): execute(calc,'window',s,fn='sum',size=2,missing='complete')


@pytest.mark.parametrize('op,params', CASES)
def test_unknown_unit_and_partial_input_fail_closed(calc,op,params):
    period='2020-Q1' if op=='roll_up' else '2020'
    s=trusted([('A',period,'1')],frequency='Q' if op=='roll_up' else 'A')
    s.columns[-1]['unit_dimension']=None
    with pytest.raises(CalculationError):
        execute(calc,op,[s,s] if op in ('ratio','share','geo_difference') else s,**params)


def test_missing_input_reason_is_retained(calc):
    s=trusted([('A','2020','1'),('B','2020',cell(None,reason='suppressed'))])
    result=execute(calc,'ratio',[s,s],left={'geo':'A'},right={'geo':'B'})
    assert 'suppressed' in result['table'][0]['cells']['value']['missing_detail']


def test_arithmetic_rejects_hidden_duplicate_alignment_keys(calc):
    s=trusted([('A','2020','1'),('A','2020','2')])
    s.columns.append(deepcopy(s.columns[0])|{'name':'extra'})
    s.row_key=('geo','period','extra')
    for i,row in enumerate(s.table): row['values']['extra']=str(i)
    with pytest.raises(CalculationError): execute(calc,'window',s,fn='mean',size=1,missing='complete')


def test_numeric_failure_and_caller_rollback_leave_no_temporary_tables(calc,connection):
    s=trusted([('A','2020','9'*256)])
    denominator=trusted([('A','2020','0.000001')],source_id='r')
    before=connection.execute('SHOW statement_timeout').fetchone()[0]
    with pytest.raises(CalculationError):
        execute(calc,'ratio',[s,denominator],left={'geo':None},right={'geo':None})
    assert connection.execute('SHOW statement_timeout').fetchone()[0]==before
    assert connection.execute("SELECT count(*) FROM pg_class WHERE relnamespace=pg_my_temp_schema() AND relname LIKE 'calc_%%'").fetchone()[0]==0
    connection.execute('CREATE TEMP TABLE arith_caller_owned(id integer)')
    try:
        with pytest.raises(RuntimeError),connection.transaction():
            connection.execute('INSERT INTO arith_caller_owned VALUES(1)')
            execute(calc,'window',trusted([('A','2020','1')]),fn='mean',size=1,missing='complete')
            raise RuntimeError('caller rollback')
        assert connection.execute('SELECT count(*) FROM arith_caller_owned').fetchone()[0]==0
    finally: connection.execute('DROP TABLE arith_caller_owned')


def test_numeric_timeout_restores_timeout_and_connection(calc,connection,monkeypatch):
    from contextlib import contextmanager
    original=calc._engine._rows
    @contextmanager
    def slow_rows(rows):
        with original(rows) as table:
            connection.execute('SELECT pg_sleep(0.1)')
            yield table
    monkeypatch.setattr(calc._engine,'_rows',slow_rows)
    connection.execute("SET statement_timeout='10ms'")
    try:
        with pytest.raises(CalculationError) as error:
            execute(calc,'window',trusted([('A','2020','1')]),fn='mean',size=1,missing='complete')
        assert error.value.code=='TIMEOUT'
        assert connection.execute('SHOW statement_timeout').fetchone()[0]=='10ms'
        assert connection.execute("SELECT count(*) FROM pg_class WHERE relnamespace=pg_my_temp_schema() AND relname LIKE 'calc_%%'").fetchone()[0]==0
    finally: connection.execute('SET statement_timeout=0')
