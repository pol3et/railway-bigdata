from copy import deepcopy
from dataclasses import replace
import pytest
from railway_engine.ask.compile import CompileError
from railway_engine.ask.execute import execute_pipeline, check_results
from .fixtures import snapshot
from .test_arithmetic_compile import compile_steps


@pytest.mark.parametrize('steps', [
    [{'op':'geo_difference','left':{'source':None,'geo':'HU'},'right':{'source':None,'geo':'AT'}}],
    [{'op':'cagr','from':'2010','to':'2014','by':'geo','basis':'year'}],
    [{'op':'window','fn':'mean','size':3,'missing':'complete'}],
    [{'op':'select_point','period':'2014'},{'op':'aggregate','fn':'median','across':'geo'}],
    [{'op':'select_point','period':'2014'},{'op':'sort','field':'value','order':'asc'}],
])
def test_arithmetic_executes_and_checks_every_edge(connection,steps):
    snap=snapshot(); p=compile_steps(steps,snap=snap)
    answer=execute_pipeline(p,snap,connection)
    assert check_results(p,answer,snap)
    assert answer['views'] and answer['claims']
    last=answer['steps'][-1]
    for row in last['table']:
        assert last['cell_lineage'][row['row_id']]['value'] or row['cells']['value']['missing_reason']
    damaged=deepcopy(answer)
    row=next(r for r in damaged['steps'][-1]['table'] if r['cells']['value']['value'] is not None)
    damaged['steps'][-1]['cell_lineage'][row['row_id']]['value'].pop()
    with pytest.raises(CompileError,match='RESULT_'): check_results(p,damaged,snap)


def test_ascending_sort_survives_view_and_stale_pin_refused(connection):
    snap=snapshot(); p=compile_steps([{'op':'select_point','period':'2014'},{'op':'sort','field':'value','order':'asc'}])
    answer=execute_pipeline(p,snap,connection)
    want=[r['row_id'] for r in answer['steps'][-1]['table']]
    assert all([r['row_id'] for r in v['render_tables']['main']]==want for v in answer['views'])
    with pytest.raises(CompileError,match='CALCULATIONS'):
        execute_pipeline(replace(p,calculations_sha256='b'*64),snap,connection)


def test_quarterly_rollup_renders_annual_unit_scope_and_caveat(connection):
    from railway_engine.ask.compile import compile_ask
    from railway_engine.ask.catalogue import ReferenceData
    from .fixtures import TERRITORIES
    from .arithmetic_fixtures import arithmetic_snapshot
    from .test_arithmetic_compile import annual_quarterly_ask, POLICY
    snap=arithmetic_snapshot(); a=annual_quarterly_ask()
    p=compile_ask(a,snap,question='hungurary 2023 quarters',trusted_context={'metric':['rail.passenger_km']},
                  reference=ReferenceData(territories=TERRITORIES),skill=POLICY)
    answer=execute_pipeline(p,snap,connection)
    assert len(answer['sources'][0]['table'])==1 and len(answer['sources'][1]['table'])==4
    assert answer['steps'][0]['table'][0]['values']['period']=='2023'
    assert answer['steps'][0]['table'][0]['cells']['value']['value']=='9300'
    assert any('four published quarters' in c['text'] for c in answer['claims'])


def test_share_uses_native_published_reference(connection):
    from .fixtures import ask
    a=ask(); a['references']=[{'id':'EU27_2020','from':{'heard':'EU27_2020'}}]
    steps=[{'op':'share','left':{'source':None,'geo':'HU'},'right':{'source':{'kind':'reference','index':0},'geo':'EU27_2020'}}]
    snap=snapshot(); p=compile_steps(steps,a=a)
    answer=execute_pipeline(p,snap,connection)
    assert answer['steps'][0]['table'][0]['cells']['value']['value'] is not None
    assert answer['steps'][0]['columns'][-1]['unit_code']=='percent'
    assert any('as share of' in c['text'] for c in answer['claims'] if not c['reference'])
    assert all(' minus ' not in c['text'] for c in answer['claims'] if not c['reference'])


def test_caveat_is_visible_in_every_statistic_view(connection):
    p=compile_steps([{'op':'select_point','period':'2014'},{'op':'aggregate','fn':'median','across':'geo'}])
    answer=execute_pipeline(p,snapshot(),connection)
    assert all(any('Median of reporting country values; not a total.' in r['values'].get('_vw_text','')
                   for r in v['render_tables']['annotations']) for v in answer['views'])


def test_partial_statistic_has_coverage_in_rendered_cells(connection):
    from .fixtures import ask
    a=ask(2)
    p=compile_steps([{'op':'select_point','period':'2025'},{'op':'aggregate','fn':'mean','across':'geo'}],a=a)
    answer=execute_pipeline(p,snapshot(),connection)
    # all_reporting discloses exclusions at compile time. An explicit four-country
    # cohort below keeps one empty cell for the statistic's reporting coverage.
    a['geo_set']=None; a['highlight']=[]
    a['geos']=[{'id':g,'from':{'context':'cohort'}} for g in ('AT','HU','DE','BE')]
    p=compile_steps([{'op':'select_point','period':'2025'},{'op':'aggregate','fn':'mean','across':'geo'}],a=a,
                    trusted_context={'cohort':['AT','HU','DE','BE']})
    answer=execute_pipeline(p,snapshot(),connection)
    assert answer['steps'][-1]['table'][0]['cells']['value']['value'] is not None
    assert 'partial' in answer['steps'][-1]['table'][0]['cells']['value']['cell_flags']
    assert all(c['coverage'] and c['coverage']['observed']==3 for view in answer['views'] for c in view['cells'] if c['value'] is not None)


@pytest.mark.parametrize('damage',['value','status','flags','coverage','caveat'])
def test_arithmetic_result_admission_rejects_value_status_and_caveat_tampering(connection,damage):
    p=compile_steps([{'op':'select_point','period':'2014'},{'op':'aggregate','fn':'median','across':'geo'}])
    snap=snapshot(); answer=execute_pipeline(p,snap,connection)
    result=answer['steps'][-1]; row=result['table'][0]
    if damage=='value': row['values']['value']=row['cells']['value']['value']='9999'
    elif damage=='status': row['cells']['value']['value_status']='filled'
    elif damage=='flags': row['cells']['value']['cell_flags']=[]
    elif damage=='coverage': result['coverage']=[{'forged':'coverage'}]
    elif damage=='caveat': result['diagnostics']=[]
    with pytest.raises(CompileError,match='RESULT_'): check_results(p,answer,snap)


def test_cagr_large_values_keep_twelve_place_admission(connection):
    from fractions import Fraction
    from .fixtures import ask
    a=ask(); a['geos']=a['geos'][1:]; a['period'].update({'from':'2010','to':'2011'})
    snap=snapshot()
    series={s['id'] for s in snap['series'] if s['dimensions']['geo']=='AT'}
    for row in snap['observations']:
        if row['series_id'] in series and row['period_key'] in ('2010','2011'):
            row['value_num']='3' if row['period_key']=='2010' else str(10**160+1)
    p=compile_steps([{'op':'cagr','from':'2010','to':'2011','by':'geo','basis':'year'}],a=a,snap=snap)
    answer=execute_pipeline(p,snap,connection)
    actual=Fraction(answer['steps'][0]['table'][0]['cells']['value']['value'])
    expected=(Fraction(10**160+1,3)-1)*100
    assert abs(actual-expected)<=Fraction(1,10**12)


def test_rollup_then_cagr_uses_transformed_annual_endpoints(connection):
    from railway_engine.ask.compile import compile_ask
    from railway_engine.ask.catalogue import ReferenceData
    from .arithmetic_fixtures import arithmetic_snapshot
    from .test_arithmetic_compile import annual_quarterly_ask, POLICY
    from .fixtures import TERRITORIES
    a=annual_quarterly_ask(); a['period']['to']='2024'
    a['measures'][1]['scope']['period']['to']='2024-Q4'
    steps=a['steps']+[{'op':'cagr','from':'2023','to':'2024','by':'geo','basis':'year'}]
    a['steps']=steps; a['outputs']=[{'show':'series','source':0},{'show':'step','step':1}]
    p=compile_ask(a,arithmetic_snapshot(),question='hungurary 2023 2024 quarters',trusted_context={'metric':['rail.passenger_km']},
                  reference=ReferenceData(territories=TERRITORIES),skill=POLICY)
    answer=execute_pipeline(p,arithmetic_snapshot(),connection)
    assert answer['steps'][-1]['table'][0]['cells']['value']['value'] is not None
    assert p.step_shapes[-1].frequency=='A'


def test_explicitly_excluded_aggregate_is_not_an_expected_country(connection):
    from .fixtures import ask
    a=ask(); a['geos'].append({'id':'EU27_2020','from':{'heard':'EU27_2020'}})
    steps=[{'op':'select_point','period':'2014'},
           {'op':'filter','field':'geo','cmp':'not_in','values':['EU27_2020'],'origin':{'heard':'EU27_2020'}},
           {'op':'aggregate','fn':'median','across':'geo'}]
    p=compile_steps(steps,a=a)
    answer=execute_pipeline(p,snapshot(),connection)
    assert 'partial' not in answer['steps'][-1]['table'][0]['cells']['value']['cell_flags']
    assert all(c['coverage']['expected']==2 for v in answer['views'] for c in v['cells'])
