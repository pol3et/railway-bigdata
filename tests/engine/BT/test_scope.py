"""The checked Pipeline fixes native rows, operations, empty reasons and lineage."""
from copy import deepcopy
import pytest
from railway_engine.ask.compile import CompileError
from railway_engine.ask.execute import execute_pipeline,check_results
from railway_engine.ask.wire import decode_plan_call
from tests.engine.SS.fixtures import ask_value,freeze_planned


def computed(db,ctx,end='2014'):
    frozen=freeze_planned(db,ctx,ask_value(last=end))
    return frozen,execute_pipeline(frozen.pipeline,frozen.snapshot,db)


def test_admission_rejects_each_changed_slot_before_mutation(db,ctx):
    from railway_engine.ask.wire import plan_tools
    assert not {'stats_query','analyze','render_widget'} & {t['name'] for t in plan_tools()}
    for args in ({'metric_id':'rail.passengers'},{'geo':['HU']},{'frequency':'Q'},
                 {'period_from':'2011'},{'period_to':'2014'},{'binding_id':'national'},
                 {'rollup_to':'A'},{'other_publishers':'check'},{'dim1':'unit','values1':['THS_PAS']}):
        with pytest.raises(ValueError):decode_plan_call('stats_query',args)
    assert db.execute('SELECT count(*) FROM serve.widget_version').fetchone()[0]==0


def test_full_results_and_frozen_defaults(db,ctx):
    frozen,answer=computed(db,ctx)
    assert check_results(frozen.pipeline,answer,frozen.snapshot)
    assert answer['status']=='completed'
    assert {r['values']['geo'] for r in answer['steps'][0]['table']}=={'AT','HU'}
    assert {r['values']['difference'] for r in answer['steps'][0]['table']}=={'57','1718'}
    assert frozen.pipeline.frequency=='A'
    assert frozen.pipeline.sources[0]['binding_id']=='eurostat.rail_pa_total.mio_pkm'


def test_missing_endpoints_keep_full_grid_and_all_gaps(db,ctx):
    frozen,answer=computed(db,ctx,'2023')
    assert answer['status']=='partial'
    assert len(answer['sources'][0]['table'])==28
    missing=frozen.pipeline.coverage['missing']
    assert len(missing)>8 and {r['geo'] for r in missing}=={'HU'}
    assert any(r['period']=='2023' for r in missing)
    rows=answer['steps'][0]['table']
    assert next(r['values']['difference'] for r in rows if r['values']['geo']=='AT')=='4172'
    assert next(r['values']['difference'] for r in rows if r['values']['geo']=='HU') is None


@pytest.mark.parametrize('damage',['duplicate','omit','duplicate_step','pipeline','snapshot','lineage','columns','foreign_row'])
def test_duplicate_stale_foreign_and_omitted_rows_rejected(db,ctx,damage):
    frozen,answer=computed(db,ctx);answer=deepcopy(answer);snap=deepcopy(frozen.snapshot)
    if damage=='duplicate':answer['sources'][0]['table'].append(deepcopy(answer['sources'][0]['table'][0]))
    if damage=='omit':answer['sources'][0]['table'].pop()
    if damage=='duplicate_step':answer['steps'][0]['table'].append(deepcopy(answer['steps'][0]['table'][0]))
    if damage=='pipeline':answer['pipeline_sha256']='f'*64
    if damage=='snapshot':snap['observations'][0]['value_num']='999999'
    if damage=='lineage':answer['sources'][0]['row_lineage']={}
    if damage=='columns':answer['sources'][0]['columns'][2]['unit_code']='other'
    if damage=='foreign_row':answer['sources'][0]['table'][0]['row_id']='foreign'
    with pytest.raises(CompileError):check_results(frozen.pipeline,answer,snap)


@pytest.mark.parametrize('reason',['not_applicable','incomplete_period','suppressed'])
def test_value_distinctions_survive_without_zero_substitution(db,ctx,reason):
    from tests.engine.AP.fixtures import snapshot,ask,TERRITORIES,Q1
    from railway_engine.ask.catalogue import ReferenceData
    from railway_engine.ask.compile import compile_ask
    data=snapshot()
    original=compile_ask(ask(),data,question=Q1,reference=ReferenceData(territories=TERRITORIES))
    execution=execute_pipeline(original,data,db)
    selected=next(r for r in execution['sources'][0]['table'] if r['values']['geo']=='HU' and r['values']['period']=='2012')
    row=next(r for r in data['observations'] if r['record_id']==selected['row_id'])
    row.update(has_value=False,value_num=None,value_status=None,missing_reason=reason)
    plan=compile_ask(ask(),data,question=Q1,reference=ReferenceData(territories=TERRITORIES))
    answer=execute_pipeline(plan,data,db)
    cells=[c for source in answer['sources'] for r in source['table'] for c in r['cells'].values()]
    assert any(c['value'] is None and c['missing_reason']==reason for c in cells)
    assert check_results(plan,answer,data)


def test_empty_and_unrepresentable_grid_refuse_before_writes(db,ctx):
    from railway_engine.ask.compile import compile_ask
    from tests.engine.AP.fixtures import snapshot,ask,TERRITORIES,Q1
    from railway_engine.ask.catalogue import ReferenceData
    data=snapshot()
    for row in data['observations']:row.update(has_value=False,value_num=None,value_status=None,missing_reason='not_observed')
    plan=compile_ask(ask(),data,question=Q1,reference=ReferenceData(territories=TERRITORIES))
    assert plan.coverage['observed']==0
    empty=execute_pipeline(plan,data,db)
    assert not empty['claims'] and not any(c['value'] is not None for source in empty['sources'] for row in source['table'] for c in row['cells'].values())
    value=ask_value(first='1800',last='2026')
    with pytest.raises(CompileError):freeze_planned(db,ctx,value)
    assert db.execute('SELECT count(*) FROM serve.widget_version').fetchone()[0]==0


@pytest.mark.parametrize('variant,reason',[('partial','PARTIAL_ENDPOINT'),('incomplete_period','ENDPOINT_MISSING'),('zero','BASE_ZERO')])
def test_synthetic_endpoint_refusals_keep_other_country(db,ctx,variant,reason):
    from railway_engine.calculations import Executor,Source
    from .fixtures import frozen_results,analysis_args
    _,source,_,_=frozen_results(db,ctx)
    row=next(r for r in source['data'] if r['values']['geo']=='HU' and r['values']['period']=='2010')
    if variant=='partial':row['cells']['value']['cell_flags'].append('partial')
    elif variant=='zero':row['cells']['value']['value']=row['values']['value']='0'
    else:
        row['values']['value']=None;row['cells']['value'].update(value=None,value_status=None,missing_reason=variant)
    args=analysis_args(source['handle'])|dict(recipe='percent_change' if variant=='zero' else 'difference')
    result=Executor(db).analyze(Source(source['data'],source['columns'],source['render_tables']['row_lineage'],**source['render_tables']['source_metadata']),args)
    assert result['refused'][0]['reason']==reason
    assert {r['values']['geo'] for r in result['rows']}=={'AT'}
