from copy import deepcopy
from dataclasses import replace

import pytest

from railway_engine.ask.compile import CompileError, compile_ask
from railway_engine.ask.catalogue import ReferenceData
from railway_engine.rules.types import SkillPolicy, EXECUTABLE_OPERATIONS
from .fixtures import ask, snapshot, TERRITORIES, Q1

OPS=('geo_difference','ratio','share','cagr','window','roll_up','filter','sort','aggregate','unit_scale')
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


def test_implicit_root_anchor_survives_scoped_composition_merge():
    from .arithmetic_fixtures import arithmetic_snapshot
    a=ask()
    a['period']={'anchor':'full_range','origin':{'context':'scope'}}
    a['measures'].append({'metric':'rail.passenger_km','from':{'context':'metrics'}})
    a['steps']=[]
    a['outputs']=[{'show':'series'}]
    p=compile_ask(a,arithmetic_snapshot(),question=Q1,reference=ReferenceData(territories=TERRITORIES),
        trusted_context={'scope':['full_range'],'metrics':['rail.passenger_km']},skill=POLICY)
    assert (p.period_from,p.period_to)==(p.sources[0]['period_from'],p.sources[0]['period_to'])
    assert all((s['period_from'],s['period_to'])==(p.period_from,p.period_to) for s in p.sources)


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


def test_duplicate_resolved_sources_rejected():
    a=ask(); a['measures']*=2; a['steps']=[]; a['outputs']=[{'show':'series'}]
    with pytest.raises(CompileError,match='DUPLICATE_SOURCE'):
        compile_ask(a,snapshot(),question=Q1,reference=ReferenceData(territories=TERRITORIES),skill=POLICY)


@pytest.mark.parametrize('step', [
    {'op':'geo_difference','left':{'source':None,'geo':'HU'},'right':{'source':None,'geo':'HU'}},
    {'op':'filter','field':'value','cmp':'gt','values':['banana'],'origin':{'heard':'above 1'}},
    {'op':'filter','field':'value','cmp':'gt','values':['1','2'],'origin':{'heard':'above 1'}},
    {'op':'filter','field':'value','cmp':'in','values':['1','1.0'],'origin':{'heard':'above 1'}},
])
def test_invalid_arithmetic_parameters_rejected_at_compile(step):
    with pytest.raises(CompileError): compile_steps([step])


def test_reviewed_cross_metric_ratio_stays_blocked_by_final_unit_rule():
    a=ask(); a['measures'].append({'metric':'rail.passenger_km','from':{'context':'metrics'}})
    step={'op':'ratio','left':{'source':{'kind':'native','index':1},'geo':None},'right':{'source':{'kind':'native','index':0},'geo':None}}
    with pytest.raises(CompileError,match='P-UNIT-1'):
        compile_steps([step],a=a,trusted_context={'metrics':['rail.passenger_km']})


def test_sort_value_does_not_compare_aggregate_and_members():
    a=ask(); a['geos'].append({'id':'EU27_2020','from':{'heard':'EU27_2020'}})
    with pytest.raises(CompileError,match='P-GEO-2'):
        compile_steps([{'op':'sort','field':'value','order':'asc'}],a=a)


def test_append_without_second_native_source_is_compile_error():
    with pytest.raises(CompileError): compile_steps([{'op':'append','source':1}])


def test_top_n_requires_rank_on_its_actual_input_branch():
    steps=[{'op':'select_point','period':'2014'}, {'op':'rank','order':'desc'},
           {'op':'summary','input':{'kind':'native','index':0},'from':'2010','to':'2014'},
           {'op':'top_n','n':1}]
    with pytest.raises(CompileError,match='top_n needs rank'): compile_steps(steps)


def test_downstream_rule_facts_use_the_derived_identity_and_semantics():
    from railway_engine.ask.arithmetic import operation_facts
    from railway_engine.catalogue import Catalogue
    steps=[{'op':'ratio','left':{'source':None,'geo':None},'right':{'source':None,'geo':None}},
           {'op':'filter','field':'value','cmp':'gt','values':['1'],'origin':{'heard':'above 1'}}]
    p=compile_steps(steps)
    value=ask(); value['steps']=steps
    operations,_=operation_facts(value,p.sources,Catalogue(snapshot()),ReferenceData(territories=TERRITORIES),allowed_operations=POLICY.operations)
    downstream=operations[1].operands
    assert len(downstream)==1
    assert downstream[0].metric_id==p.step_shapes[0].metric_id
    assert downstream[0].comparability_class==p.step_shapes[0].definition_id
    assert downstream[0].definition[0]=='rate'


def test_identical_shapes_do_not_hide_unused_sources_or_foreign_periods():
    from .arithmetic_fixtures import arithmetic_snapshot
    a=ask(); a['measures'].append(deepcopy(a['measures'][0])|{'scope':{
        'frequency':a['frequency'],'period':{'from':'2020','to':'2021','origin':{'context':'years'}}}})
    with pytest.raises(CompileError,match='UNUSED_SOURCE'):
        compile_steps([{'op':'sort','input':{'kind':'native','index':0},'field':'value','order':'asc'}],a=a,
                      snap=arithmetic_snapshot(),trusted_context={'years':[None]})
    a['outputs']=[{'show':'series'}]
    with pytest.raises(CompileError):
        compile_steps([{'op':'select_point','input':{'kind':'native','index':0},'period':'2021'}],a=a,
                      snap=arithmetic_snapshot(),trusted_context={'years':[None]})


def test_reference_aggregate_cannot_enter_a_country_rank():
    a=ask(); a['references']=[{'id':'EU27_2020','from':{'heard':'EU27_2020'}}]
    steps=[{'op':'select_point','input':{'kind':'reference','index':0},'period':'2014'}, {'op':'rank','order':'desc'}]
    with pytest.raises(CompileError,match='P-GEO-2') as caught: compile_steps(steps,a=a)
    options=[o for v in caught.value.violations for o in v['fix_options']]
    assert options and all(not o['safe'] for o in options)
    from railway_engine.ask.compile import apply_patch
    value=deepcopy(a); value['steps']=steps; value['outputs']=[{'show':'step','step':1}]
    assert any(compile_ask(apply_patch(value,o['patch']),snapshot(),question=Q1+' EU27_2020',
                          reference=ReferenceData(territories=TERRITORIES),skill=POLICY).sources for o in options)


def test_append_cannot_repeat_a_selected_source_and_scalar_sort_has_no_geo():
    from .arithmetic_fixtures import arithmetic_snapshot
    a=ask(); a['measures'].append(deepcopy(a['measures'][0])|{'scope':{
        'frequency':a['frequency'],'period':{'from':'2020','to':'2021','origin':{'context':'years'}}}})
    steps=[{'op':'append','input':{'kind':'native','index':1},'source':1}]
    with pytest.raises(CompileError): compile_steps(steps,a=a,snap=arithmetic_snapshot(),trusted_context={'years':[None]})
    steps=[{'op':'select_point','period':'2014'},{'op':'aggregate','fn':'median','across':'geo'},{'op':'sort','field':'geo','order':'asc'}]
    with pytest.raises(CompileError): compile_steps(steps)


def test_country_sum_offers_executable_median_with_checked_output_coverage(connection):
    from .fixtures import ask
    from railway_engine.rules.options import options_from_violation
    from railway_engine.ask.compile import apply_patch
    from railway_engine.ask.execute import execute_pipeline
    a=ask(2); a['steps']=[{'op':'aggregate','fn':'sum','across':'geo'}]; a['outputs']=[{'show':'step','step':0}]
    with pytest.raises(CompileError) as caught:
        compile_ask(a,snapshot(),question='rail passenger kilometres AT 2025 all countries',reference=ReferenceData(territories=TERRITORIES),skill=POLICY)
    options=[o for v in caught.value.violations for o in options_from_violation(v)]
    median=next(o for o in options if o.generator=='median_across')
    p=compile_ask(apply_patch(a,median.patch),snapshot(),question='rail passenger kilometres AT 2025 all countries',reference=ReferenceData(territories=TERRITORIES),skill=POLICY)
    answer=execute_pipeline(p,snapshot(),connection)
    assert median.coverage.output_cells==1
    assert median.coverage.usable_output_cells==1
    assert any('Median of reporting country values; not a total.' in c['text'] for c in answer['claims'])

@pytest.mark.parametrize('op',['change.diff','change.pct','summary'])
def test_directed_endpoint_change_accepts_reverse_native_span(op):
    a=ask()
    step={'op':op,'from':'2014','to':'2010'}; step.update({'by':'geo'} if op!='summary' else {}); p=compile_steps([step],a=a)
    assert (p.steps[0]['from'],p.steps[0]['to'])==('2014','2010')
    assert p.period_from=='2010' and p.period_to>='2014'

def test_directed_endpoint_change_rejects_equal_and_reverse_cagr():
    with pytest.raises(CompileError,match='endpoints must'):
        compile_steps([{'op':'change.diff','from':'2010','to':'2010','by':'geo'}])
    with pytest.raises(CompileError,match='endpoints must'):
        compile_steps([{'op':'cagr','from':'2014','to':'2010','by':'geo','basis':'year'}])
