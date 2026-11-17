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
