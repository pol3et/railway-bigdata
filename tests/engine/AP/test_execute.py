from copy import deepcopy

import pytest

from railway_engine.ask.catalogue import ReferenceData
from railway_engine.ask.compile import CompileError, compile_ask
from railway_engine.ask.execute import check_results, execute_pipeline

from .fixtures import Q1, Q2, TERRITORIES, ask, snapshot


@pytest.mark.parametrize('number', [1,2])
def test_demo_executes_with_citations(connection, number):
    snap = snapshot()
    plan = compile_ask(ask(number), snap, question=Q1 if number == 1 else Q2,
                       reference=ReferenceData(territories=TERRITORIES))
    answer = execute_pipeline(plan, snap, connection)
    assert answer['pipeline_sha256'] == plan.sha256
    assert answer['understood_as'] == plan.understood_as
    assert answer['citations']
    assert answer['views']
    if number == 1:
        assert answer['status'] == 'partial'
        assert len(answer['sources'][0]['table']) == 12
        hu = next(r for r in answer['steps'][0]['table'] if r['values']['geo'] == 'HU')
        assert hu['cells']['percent_change']['value'] is None
        assert hu['cells']['percent_change']['missing_reason']
    else:
        rows = answer['steps'][1]['table']
        assert len(rows) == 32
        assert all(r['values']['geo'] != 'EU27_2020' for r in rows)
        assert any(c['highlight'] for c in answer['claims'])
        assert len({r['values']['rank'] for r in rows}) == 32
    for result in answer['sources'] + answer['steps']:
        for row in result['table']:
            for field, cell in row['cells'].items():
                assert cell['missing_reason'] if cell['value'] is None else result['cell_lineage'][row['row_id']][field]

def test_check_results_rejects_missing_native_cell(connection):
    snap = snapshot(); p = compile_ask(ask(), snap, question=Q1, reference=ReferenceData(territories=TERRITORIES))
    answer = execute_pipeline(p, snap, connection)
    answer['sources'][0]['table'].pop()
    with pytest.raises(CompileError, match='RESULT_SCOPE'): check_results(p, answer, snap)

def test_changed_snapshot_cannot_execute(connection):
    snap = snapshot(); p = compile_ask(ask(), snap, question=Q1, reference=ReferenceData(territories=TERRITORIES))
    snap['observations'][0]['value_num'] = '999'
    with pytest.raises(CompileError, match='SNAPSHOT'): execute_pipeline(p, snap, connection)

def test_rank_change_top_one_composes(connection):
    snap=snapshot(); a=ask(); a['steps'] += [{'op':'rank','order':'desc'},{'op':'top_n','n':1}]
    a['outputs']=[{'show':'step','step':2}]
    p=compile_ask(a,snap,question=Q1, reference=ReferenceData(territories=TERRITORIES))
    answer=execute_pipeline(p,snap,connection)
    assert len(answer['steps'][2]['table']) == 1
    assert answer['steps'][2]['table'][0]['values']['geo'] == 'AT'


@pytest.mark.parametrize('mutation', ['hash', 'step_count', 'extra_source', 'native_value', 'native_status', 'step_period', 'rank_value', 'rank_status', 'missing_reason', 'claim_ref', 'view'])
def test_result_checks_reject_tampering_against_the_frozen_pipeline(connection, mutation):
    snap = snapshot()
    p = compile_ask(ask(2), snap, question=Q2, reference=ReferenceData(territories=TERRITORIES))
    answer = execute_pipeline(p, snap, connection)
    if mutation == 'hash': answer['pipeline_sha256'] = '0' * 64
    elif mutation == 'step_count': answer['steps'].pop()
    elif mutation == 'extra_source': answer['sources'].append(deepcopy(answer['sources'][0]))
    elif mutation == 'native_value':
        row = answer['sources'][0]['table'][0]
        row['values']['value'] = row['cells']['value']['value'] = '999999'
    elif mutation == 'native_status': answer['sources'][0]['table'][0]['cells']['value']['value_status'] = 'provisional'
    elif mutation == 'step_period': answer['steps'][0]['table'][0]['values']['period'] = '2024'
    elif mutation == 'rank_value':
        row = answer['steps'][1]['table'][0]
        row['values']['rank'] = row['cells']['rank']['value'] = '99'
    elif mutation == 'rank_status': answer['steps'][1]['table'][0]['cells']['rank']['value_status'] = 'filled'
    elif mutation == 'missing_reason':
        row = answer['steps'][0]['table'][0]
        row['values']['value'] = row['cells']['value']['value'] = None
        row['cells']['value']['value_status'] = None
    elif mutation == 'claim_ref': answer['claims'][0]['value_refs'] = []
    elif mutation == 'view': answer['views'].pop()
    with pytest.raises(CompileError, match='RESULT_'):
        check_results(p, answer, snap)


def test_rank_claim_cites_rank_and_view_visibly_highlights_requested_country(connection):
    snap = snapshot()
    p = compile_ask(ask(2), snap, question=Q2, reference=ReferenceData(territories=TERRITORIES))
    answer = execute_pipeline(p, snap, connection)
    claim = next(c for c in answer['claims'] if c['geo'] == 'AT')
    assert {ref['column'] for ref in claim['value_refs']} == {'value', 'rank'}
    bar = next(v for v in answer['views'] if v['view']['preset'] == 'bar')
    assert next(r for r in bar['render_tables']['main'] if r['values']['geo'] == 'AT')['values']['_vw_highlight'] == 'selected'
    main = next(layer for layer in bar['view']['ir']['layers'] if layer['id'] == 'main')
    assert main['encoding']['color']['field'] == '_vw_highlight'
    assert main['encoding']['color']['map']['selected'] != main['encoding']['color']['map']['other']
    assert all(cell['citations'] for cell in bar['cells'] if cell['value'] is not None)


def test_reference_series_have_views_claims_and_citations_without_entering_ranks(connection):
    snap = snapshot(); a = ask(2)
    a['references'] = [{'id':'EU27_2020', 'from':{'heard':'EU27_2020'}}]
    p = compile_ask(a, snap, question=Q2+' with EU27_2020 reference', reference=ReferenceData(territories=TERRITORIES))
    answer = execute_pipeline(p, snap, connection)
    assert all(r['values']['geo'] != 'EU27_2020' for r in answer['steps'][1]['table'])
    claims = [c for c in answer['claims'] if c['geo'] == 'EU27_2020']
    assert claims and all(c['reference'] and c['evidence_ids'] for c in claims)
    assert any(r['values']['geo'] == 'EU27_2020' for v in answer['views'] for r in v['render_tables']['main'])
    known = {c['evidence_id'] for c in answer['citations']}
    assert set(claims[0]['evidence_ids']) <= known


def test_zero_base_is_partial_even_when_all_native_cells_are_present(connection):
    snap = snapshot(); a = ask()
    a['geos'] = [a['geos'][1]]
    series = {s['id'] for s in snap['series'] if s['dimensions']['geo'] == 'AT'}
    for row in snap['observations']:
        if row['series_id'] in series and row['period_key'] == '2010': row['value_num'] = '0'
    p = compile_ask(a, snap, question=Q1, reference=ReferenceData(territories=TERRITORIES))
    assert p.coverage['missing'] == []
    answer = execute_pipeline(p, snap, connection)
    assert answer['status'] == 'partial'
    cell = answer['steps'][0]['table'][0]['cells']['percent_change']
    assert cell['missing_reason'] == 'undefined_calculation'
    assert 'zero' in cell['missing_detail'].lower()


def test_summary_executes_both_registered_changes_and_preserves_gaps(connection):
    snap = snapshot(); a = ask()
    a['steps'] = [{'op':'summary','from':'2010','to':'2015'}]
    a['outputs'] = [{'show':'step','step':0}]
    p = compile_ask(a,snap,question=Q1,reference=ReferenceData(territories=TERRITORIES))
    answer = execute_pipeline(p,snap,connection)
    by_geo = {row['values']['geo']:row for row in answer['steps'][0]['table']}
    assert by_geo['AT']['cells']['difference']['value'] == '5'
    assert by_geo['AT']['cells']['percent_change']['value'] == '5'
    assert by_geo['HU']['cells']['difference']['value'] is None
    assert by_geo['HU']['cells']['percent_change']['value'] is None
    assert answer['status'] == 'partial'


def test_missing_endpoint_cannot_be_replaced_with_a_derived_number(connection):
    from railway_engine.ask.execute import _check_step_shape, _native

    snap=snapshot(); p=compile_ask(ask(),snap,question=Q1,reference=ReferenceData(territories=TERRITORIES))
    answer=execute_pipeline(p,snap,connection)
    row=next(row for row in answer['steps'][0]['table'] if row['values']['geo']=='HU')
    row['values']['percent_change']='1'
    row['cells']['percent_change'].update(value='1',value_status='observed',cell_flags=['derived'],missing_reason=None,missing_detail=None)
    native = _native(p,snap,p.sources[0])
    forged = native.with_result(answer['steps'][0],value_field='percent_change')
    with pytest.raises(CompileError,match='RESULT_STEP_VALUE'):
        _check_step_shape(p.steps[0],native,forged,[native])
