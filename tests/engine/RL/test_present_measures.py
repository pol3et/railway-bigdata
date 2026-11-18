"""QA028/029: checked operation semantics, not a generic value column."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from railway_engine.runtime.loop.publication import answer_projection
from railway_engine.runtime.loop.summary import summary_facts, default_draft, resolve_summary
from tests.engine.RL.test_agentic_answer import result


def calculated(op, parameters, *, value='3.945258785698', unit='percent', operands=None):
    source = result()
    source['data'] = source['data'][:1]
    source['columns'] = source['columns'][:-1]
    row = source['data'][0]
    row['values'] = dict(geo='AT',period='2014',value=value)
    row['cells'] = {'value':row['cells']['value'] | dict(value=value,cell_flags=['derived'])}
    source['columns'][-1]['unit_code'] = unit
    source['render_tables'].update(label='Rail passenger-kilometres', calculation=dict(
        operation=op, parameters=parameters, output_shape=dict(grain='cross_section',frequency='A',value_field='value'),
        operands=operands or [dict(label='Rail passenger-kilometres',frequency='A',value_field='value')]))
    return source


def project(source):
    pipeline=SimpleNamespace(highlight=(),not_applied=(),coverage=dict(expected=1,observed=1,missing=[]))
    answer,_=answer_projection(pipeline,[source],[],status='completed')
    facts=summary_facts(answer,[source])
    sentences=resolve_summary(default_draft(facts),facts)
    text=''.join(s.get('text','') for sentence in sentences for s in sentence['segments'])
    return answer,text


@pytest.mark.parametrize('op,params,required',[
    ('cagr',{'from':'2010','to':'2014','basis':'year'},('compound annual growth rate','2010','2014')),
    ('window',{'fn':'mean','size':3,'missing':'complete'},('trailing 3-year mean','ending in 2014')),
    ('share',{'left':{'geo':'AT'},'right':{'geo':'EU27_2020'}},('share','Austria','European Union')),
    ('ratio',{'left':{'geo':None},'right':{'geo':None}},('ratio','divided by')),
    ('geo_difference',{'left':{'geo':'AT'},'right':{'geo':'HU'}},('difference','Austria','Hungary')),
])
def test_claim_and_summary_name_the_checked_measure(op,params,required):
    source=calculated(op,params)
    original=deepcopy(source)
    answer,text=project(source)
    for word in required:
        assert word in text, text
        assert word in answer['claims'][0]['text'], answer
    assert source==original


def test_pair_shape_has_a_named_subject_instead_of_requiring_geo():
    source=calculated('geo_difference',{'left':{'geo':'AT'},'right':{'geo':'HU'}},unit='MIO_PKM')
    source['data'][0]['values'].pop('geo')
    source['data'][0]['values'].update(geo_left='AT',geo_right='HU')
    answer,text=project(source)
    assert 'Austria' in text and 'Hungary' in text and answer['claims'][0]['evidence_ids']


def test_summary_uses_neutral_agreement_and_bounded_display_precision():
    source=result('stats_query');source['data']=source['data'][:1]
    source['columns']=source['columns'][:-1]
    source['data'][0]['cells']['value']['value']='145500.125'
    source['data'][0]['values']['value']='145500.125'
    _,text=project(source)
    assert 'the value of Rail passengers in 2025 was' in text
    assert '145,500.1 ' in text and '145,500.125' not in text
    assert source['data'][0]['cells']['value']['value']=='145500.125'


def test_incomplete_window_is_not_an_incomplete_publisher_period():
    source=calculated('window',{'fn':'mean','size':3,'missing':'complete'},value=None,unit='THS_T')
    source['data'][0]['cells']['value'].update(value_status=None,missing_reason='incomplete_period',missing_detail='Window lacks inputs.')
    answer,_=project(source)
    assert 'window' in answer['coverage'][0]['detail']
    assert 'publisher periods' not in answer['coverage'][0]['detail']


def test_window_display_does_not_add_precision_beyond_its_inputs():
    source=calculated('window',{'fn':'mean','size':3,'missing':'complete'},value='105236.333333333333',unit='THS_T',
        operands=[dict(measure={'label':'Rail freight tonnes','timing':'point','decimals':0})])
    _,text=project(source)
    assert '105,236 thousand tonnes' in text
    assert source['data'][0]['cells']['value']['value']=='105236.333333333333'


def test_selection_preserves_the_input_measure_and_interval():
    from railway_engine.runtime.loop.measures import measure
    source=calculated('select_point',{'period':'2014'})
    original=dict(label='change in Rail passengers',timing='span',start='2010',end='2014',decimals=0)
    source['render_tables']['calculation']['operands']=[dict(measure=original)]
    source['render_tables']['calculation']['output_shape']['value_field']='difference'
    assert measure(source,'difference')==original


def test_source_gap_keeps_native_identity_when_only_window_output_is_shown():
    from railway_engine.runtime.loop.gaps import gap_coverage
    source=calculated('window',{'fn':'mean','size':3,'missing':'complete'},value=None,unit='THS_T')
    source['render_tables']['source_metadata'].update(binding_id='binding',metric_id='rail.freight_tonnes',frequency='A')
    source['render_tables']['base_label']='Rail freight tonnes'
    source['render_tables']['calculation']['operands'][0]['label']='Rail freight tonnes'
    source['data'][0]['cells']['value'].update(value_status=None,missing_reason='not_observed')
    pipeline=SimpleNamespace(sources=[dict(id='s1',metric_id='rail.freight_tonnes',binding_id='binding',frequency='A')],
        coverage=dict(missing=[dict(path='/sources/s1',geo='AT',period='2014',reason='not_observed')]))
    groups=gap_coverage(pipeline,[source])
    assert groups[0]['gap']['metric_label']=='Rail freight tonnes'
    assert len(groups)==2
    assert 'trailing 3-year mean' in groups[1]['gap']['metric_label']


def test_selected_window_gap_still_explains_the_window_inputs():
    source=calculated('select_point',{'period':'2014'},value=None,unit='THS_T',operands=[dict(
        measure=dict(label='trailing 3-year mean of Rail freight tonnes',timing='window',decimals=0))])
    source['data'][0]['cells']['value'].update(value_status=None,missing_reason='incomplete_period')
    answer,_=project(source)
    assert 'incomplete rolling windows' in answer['coverage'][0]['detail']


def test_missing_calculation_explains_suppressed_inputs():
    source=calculated('cagr',{'from':'2010','to':'2014','basis':'year'},value=None)
    source['data'][0]['cells']['value'].update(value_status=None,missing_reason='suppressed')
    answer,_=project(source)
    assert 'could not be calculated' in answer['coverage'][0]['detail']
    assert 'suppressed) input values' in answer['coverage'][0]['detail']
