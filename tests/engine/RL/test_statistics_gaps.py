from copy import deepcopy
from types import SimpleNamespace

from railway_engine.runtime.loop.publication import answer_projection


def missing_result(periods, *, reason='suppressed', metric='passengers', binding='eurostat-passengers', frequency='A'):
    def cell():
        return dict(value=None, value_status=None, missing_reason=reason, missing_detail='Publisher detail', flags=[], cell_flags=[])
    return dict(handle=binding + frequency + metric, kind='stats_query',
        columns=[dict(name='value', data_type='decimal', unit_code='THS_PAS')],
        data=[dict(row_id=p, values=dict(geo='HU', period=p, value=None), cells={'value':cell()}, evidence_ids=[]) for p in periods],
        render_tables=dict(label='Rail passengers', binding={'publisher_label':'Eurostat'},
            source_metadata=dict(value_field='value', metric_id=metric, binding_id=binding,
                binding_version_id=binding+'-v1', publisher_id='eurostat', frequency=frequency)))


def project(results, missing=()):
    meta=results[0]['render_tables']['source_metadata']
    pipeline=SimpleNamespace(highlight=(), not_applied=(), sources=[meta | {'id':'s1'}], coverage={'missing':list(missing)})
    return answer_projection(pipeline, results, [], status='partial')[0]


def test_suppressed_gaps_group_disjoint_periods_and_retain_every_cell():
    source=missing_result(['2015','2016','2018','2019','2020'])
    original=deepcopy(source)
    answer=project([source], [dict(path='/sources/s1', geo='HU', period=p, reason='suppressed') for p in ['2015','2016','2018','2019','2020']])
    assert len(answer['coverage']) == 1
    entry=answer['coverage'][0]
    assert entry['state'] != 'not_observed'
    assert entry['detail'] == "Eurostat withheld (suppressed) Hungary's Rail passengers values for 2015–2016, 2018–2020."
    gap=entry['gap']
    assert gap['version'] == 'statistics-gap/1'
    assert gap['missing_reason'] == 'suppressed'
    assert gap['ranges'] == [{'from':'2015','to':'2016'}, {'from':'2018','to':'2020'}]
    assert [c['period'] for c in gap['cells']] == ['2015','2016','2018','2019','2020']
    assert all(c['handle'] == source['handle'] and c['missing_detail']=='Publisher detail' for c in gap['cells'])
    assert source == original


def test_gap_grouping_separates_typed_reasons_metrics_bindings_and_frequencies():
    cases=[missing_result(['2015']), missing_result(['2016'], reason='not_observed'),
           missing_result(['2015'], metric='distance'), missing_result(['2015'], binding='ksh-passengers'),
           missing_result(['2015-Q4','2016-Q1','2016-Q3'], frequency='Q')]
    cases[1]['data'][0]['cells']['value']['missing_detail']='suppressed source_failed words are not reason codes'
    answer=project(cases)
    assert len(answer['coverage']) == 5
    absent=next(c for c in answer['coverage'] if c.get('gap',{}).get('missing_reason')=='not_observed')
    assert 'withheld' not in absent['detail'] and 'could not be read' not in absent['detail']
    quarterly=next(c['gap'] for c in answer['coverage'] if c['gap']['frequency']=='Q')
    assert quarterly['ranges'] == [{'from':'2015-Q4','to':'2016-Q1'}, {'from':'2016-Q3','to':'2016-Q3'}]


def test_gap_details_never_truncate_at_the_old_card_limit():
    results=[missing_result(['2020'], binding=f'binding-{i}') for i in range(105)]
    answer=project(results)
    assert len(answer['coverage']) == 105
    assert sum(len(c['gap']['cells']) for c in answer['coverage']) == 105


def test_partial_flag_is_incomplete_period_without_interpreting_prose():
    source=missing_result(['2020'], reason=None)
    source['data'][0]['cells']['value'].update(value='100', value_status='observed', cell_flags=['partial'])
    source['data'][0]['values']['value']='100'
    answer=project([source])
    gap=answer['coverage'][0]['gap']
    assert gap['missing_reason']=='incomplete_period'
    assert gap['cells'][0]['missing_reason'] is None
    assert gap['cells'][0]['cell_flags']==['partial']
    assert not answer['claims']


def test_gap_details_include_missing_fields_beyond_the_claim_projection():
    source=missing_result(['2020'])
    source['kind']='analysis'
    source['render_tables']['source_metadata']['value_field']='difference'
    source['columns'].append(dict(name='difference',data_type='decimal',unit_code='THS_PAS'))
    row=source['data'][0]
    row['values']['difference']=None
    row['cells']['difference']=dict(value=None,value_status=None,missing_reason='undefined_calculation',
        missing_detail='An input is absent.',flags=[],cell_flags=[])
    answer=project([source])
    cells=[cell for entry in answer['coverage'] for cell in entry['gap']['cells']]
    assert {cell['field'] for cell in cells}=={'value','difference'}
    assert {entry['gap']['missing_reason'] for entry in answer['coverage']}=={'suppressed','undefined_calculation'}
