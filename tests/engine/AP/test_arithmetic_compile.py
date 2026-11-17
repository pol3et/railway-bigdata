from copy import deepcopy
from dataclasses import replace

import pytest

from railway_engine.ask.compile import CompileError, compile_ask
from railway_engine.ask.catalogue import ReferenceData
from railway_engine.rules.types import SkillPolicy, EXECUTABLE_OPERATIONS
from .fixtures import ask, snapshot, TERRITORIES, Q1

OPS=('geo_difference','ratio','share','cagr','window','roll_up','filter','sort','aggregate')
POLICY=SkillPolicy('statistics','fixture',EXECUTABLE_OPERATIONS+OPS,('plan',),'a'*64)


def compile_steps(steps, *, a=None, snap=None, **kw):
    a=deepcopy(a or ask()); a['steps']=steps; a['outputs']=[{'show':'step','step':len(steps)-1}]
    return compile_ask(a,snap or snapshot(),question=Q1+' rail passenger kilometres AT all countries 2025 EU27_2020 2010 2014 above 1',
                       reference=ReferenceData(territories=TERRITORIES),skill=POLICY,**kw)


@pytest.mark.parametrize('steps,grain', [
    ([{'op':'geo_difference','left':{'source':None,'geo':'HU'},'right':{'source':None,'geo':'AT'}}], 'pair_series'),
    ([{'op':'ratio','left':{'source':None,'geo':'HU'},'right':{'source':None,'geo':'AT'}}], 'pair_series'),
    ([{'op':'cagr','from':'2010','to':'2014','by':'geo','basis':'year'}], 'cross_section'),
    ([{'op':'window','fn':'mean','size':3,'missing':'complete'}], 'series'),
    ([{'op':'filter','field':'value','cmp':'gt','values':['1'],'origin':{'heard':'above 1'}}, {'op':'sort','field':'value','order':'asc'}], 'series'),
    ([{'op':'select_point','period':'2014'},{'op':'aggregate','fn':'median','across':'geo'}], 'scalar'),
])
def test_compiles_typed_arithmetic_with_calculation_pin(steps,grain):
    p=compile_steps(steps)
    assert p.step_shapes[-1].grain == grain
    assert len(p.calculations_sha256)==64
    assert p.sha256 != replace(p,calculations_sha256='b'*64).sha256


def test_offline_allowlist_remains_frozen():
    a=ask(); a['steps']=[{'op':'sort','field':'value','order':'asc'}]
    a['outputs']=[{'show':'step','step':0}]
    with pytest.raises(CompileError,match='P-OP-1'):
        compile_ask(a,snapshot(),question=Q1,reference=ReferenceData(territories=TERRITORIES))


@pytest.mark.parametrize('ref', [{'kind':'step','index':0},{'kind':'step','index':5},{'kind':'native','index':1},{'kind':'reference','index':0}])
def test_forward_missing_references_rejected(ref):
    with pytest.raises(CompileError): compile_steps([{'op':'sort','field':'value','order':'asc','input':ref}])


def test_reference_publisher_share():
    a=ask(); a['references']=[{'id':'EU27_2020','from':{'heard':'EU27_2020'}}]
    step={'op':'share','left':{'source':{'kind':'native','index':0},'geo':'HU'},
          'right':{'source':{'kind':'reference','index':0},'geo':'EU27_2020'}}
    p=compile_steps([step],a=a)
    assert p.step_shapes[0].semantics['unit_code']=='percent'


def test_filter_origin_is_verified():
    with pytest.raises(CompileError,match='P-ENT-1'):
        compile_steps([{'op':'filter','field':'value','cmp':'gt','values':['1'],'origin':{'heard':'fabricated'}}])


def test_statistic_rejects_publisher_aggregate():
    a=ask(); a['geos'].append({'id':'EU27_2020','from':{'heard':'EU27_2020'}})
    with pytest.raises(CompileError,match='P-GEO-2'):
        compile_steps([{'op':'select_point','period':'2014'},{'op':'aggregate','fn':'median','across':'geo'}],a=a)


def test_native_source_can_branch_without_append():
    steps=[{'op':'select_point','period':'2014'},
           {'op':'window','input':{'kind':'native','index':0},'fn':'mean','size':2,'missing':'complete'}]
    p=compile_steps(steps)
    assert p.step_shapes[-1].grain=='series'


def annual_quarterly_ask():
    a=ask(); a['geos']=[a['geos'][0]]
    a['period']={'from':'2023','to':'2023','origin':{'heard':'2023'}}
    a['measures'][0]['metric']='rail.passenger_km'
    a['measures'][0]['from']={'context':'metric'}
    a['measures'].append(deepcopy(a['measures'][0])|{'scope':{
        'frequency':{'value':'Q','origin':{'heard':'quarters'}},
        'period':{'from':'2023-Q1','to':'2023-Q4','origin':{'heard':'2023'}}}})
    a['steps']=[{'op':'roll_up','input':{'kind':'native','index':1},'to':'A','fn':'sum','missing':'complete'}]
    a['outputs']=[{'show':'series','source':0},{'show':'step','step':0}]
    return a


def test_per_source_scopes_annual_and_quarterly():
    from .arithmetic_fixtures import arithmetic_snapshot
    a=annual_quarterly_ask()
    p=compile_ask(a,arithmetic_snapshot(),question='hungurary 2023 quarters',trusted_context={'metric':['rail.passenger_km']},
                  reference=ReferenceData(territories=TERRITORIES),skill=POLICY)
    assert [(s['frequency'],s['period_from'],s['period_to']) for s in p.sources]==[('A','2023','2023'),('Q','2023-Q1','2023-Q4')]
    assert p.step_shapes[0].frequency=='A'
    assert len(p.expected_cells)==5


@pytest.mark.parametrize('field,value', [('frequency',{'value':'Q','origin':{'heard':'invented'}}),
                                         ('period',{'from':'2023-Q1','to':'2023-Q4','origin':{'heard':'invented'}})])
def test_per_source_scope_origin_verified(field,value):
    from .arithmetic_fixtures import arithmetic_snapshot
    a=annual_quarterly_ask(); a['measures'][1]['scope'][field]=value
    with pytest.raises(CompileError,match='P-ENT-1'):
        compile_ask(a,arithmetic_snapshot(),question='hungurary 2023 quarters',trusted_context={'metric':['rail.passenger_km']},
                    reference=ReferenceData(territories=TERRITORIES),skill=POLICY)


def test_binary_geography_must_be_in_proved_scope():
    with pytest.raises(CompileError):
        compile_steps([{'op':'geo_difference','left':{'source':None,'geo':'DE'},'right':{'source':None,'geo':'AT'}}])
