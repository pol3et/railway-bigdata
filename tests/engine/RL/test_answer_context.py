"""QA007/008/012/013/022: catalogue context and checked comparison facts."""
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest

from railway_engine.ask.compile import compile_ask
from railway_engine.runtime.loop.publication import answer_projection
from railway_engine.runtime.loop.summary import summary_facts, default_draft, resolve_summary
from .test_decision_offers import reading, policy
from .test_agentic_answer import result
from tests.engine.AP.fixtures import snapshot


def test_latest_interpretation_names_latest_held_not_current_year():
    value, context = reading()
    value['period']={'anchor':'latest','origin':{'default':'period.latest'}}
    plan = compile_ask(value, snapshot(), **context)
    assert 'latest held' in plan.understood_as and '2025' in plan.understood_as


def test_quarterly_definition_comes_from_selected_binding():
    value, context = reading(first='2025-Q1',last='2025-Q1')
    value['frequency']={'value':'Q','origin':{'context':'test'}}
    context['trusted_context']['test'].append('Q')
    data = snapshot()
    binding = next(b for b in data['bindings'] if b['binding_key']=='eurostat.rail_pa_quartal.mio_pkm')
    sid = str(uuid4()); rid = str(uuid4())
    data['series'].append(dict(id=sid,dataset_id=binding['dataset_id'],frequency='Q',dimensions=binding['native_filter']|{'geo':'AT'}))
    data['observations'].append(dict(series_id=sid,period_key='2025-Q1',record_id=rid,evidence_id=rid,
        has_value=True,value_num='100',value_status='observed',missing_reason=None,flags=[],cell_flags=[]))
    plan = compile_ask(value, data, **context)
    assert binding['definition_note'] in plan.understood_as
    assert binding['population_note'] in plan.understood_as


def test_two_metrics_explain_distinct_definitions():
    value, context = reading(geos=('AT','HU'))
    metrics = ['rail.freight_tonnes','rail.freight_tonne_km']
    value['measures']=[{'metric':m,'from':{'context':'test'}} for m in metrics]
    context['trusted_context']['test'].extend(metrics)
    data = snapshot()
    plan = compile_ask(value,data,**context)
    for metric in data['metrics']:
        if metric['metric_key'] in metrics:
            assert metric['definition'] in plan.understood_as


def test_filter_interpretation_keeps_threshold_comparator_and_native_unit():
    value, context = reading(geos=('AT','HU'),steps=[{'op':'select_point','period':'2014'},
        {'op':'filter','field':'value','cmp':'gt','values':['2000'],'origin':{'context':'test'}},
        {'op':'rank','order':'desc'}],outputs=[{'show':'step','step':2}])
    plan = compile_ask(value,snapshot(),skill=policy(),**context)
    assert 'more than 2,000 million passenger-km' in plan.understood_as


def test_summary_identifies_extremes_with_original_cell_references():
    source = result('stats_query')
    from railway_engine.rules.answer import answer_policy
    source['render_tables']['answer_context']=answer_policy()['context']|{'country_geos':['AT','HU','DE','FR','PL']}
    source['columns']=[c for c in source['columns'] if c['name']!='rank']
    rows = []
    for geo, number in [('AT','50'),('HU','30'),('DE','100'),('FR','80'),('PL','60'),('EU27_2020','1000')]:
        row = deepcopy(source['data'][0]); row['row_id']=str(uuid4())
        row['values']={'geo':geo,'period':'2025','value':number}
        row['cells']={'value':row['cells']['value']|{'value':number}}
        rows.append(row)
    source['data']=rows
    pipeline = SimpleNamespace(highlight=(),not_applied=(),coverage=dict(expected=5,observed=5,missing=[]))
    answer, _ = answer_projection(pipeline,[source],[],status='completed')
    facts = summary_facts(answer,[source])
    summary = resolve_summary(default_draft(facts),facts)
    text = ' '.join(s.get('text','') for sentence in summary for s in sentence['segments'])
    assert 'Largest observed' in text and 'Smallest observed' in text
    by_id = {r['row_id']:r for r in rows}
    extreme_subjects = {by_id[facts[s['fact_id']]['ref']['row_id']]['values']['geo'] for s in summary
        if 'observed value among' in facts[s['fact_id']]['values']['qualification']}
    assert extreme_subjects=={'DE','HU'}


def test_summary_keeps_required_extremes_from_distinct_sources_of_same_metric():
    from railway_engine.rules.answer import answer_policy
    sources = []
    for shift in (0, 1):
        source = result('stats_query')
        source['handle']=str(uuid4())
        source['render_tables']['answer_context']=answer_policy()['context']|{'country_geos':['AT','HU']}
        source['columns']=[c for c in source['columns'] if c['name']!='rank']
        rows = []
        for geo, number in [('AT',100+shift),('HU',30+shift)]:
            row = deepcopy(source['data'][0]); row['row_id']=str(uuid4())
            row['values']={'geo':geo,'period':'2025','value':str(number)}
            row['cells']={'value':row['cells']['value']|{'value':str(number)}}
            rows.append(row)
        source['data']=rows
        sources.append(source)
    pipeline = SimpleNamespace(highlight=(),not_applied=(),coverage=dict(expected=4,observed=4,missing=[]))
    answer, _ = answer_projection(pipeline,sources,[],status='completed')
    facts = summary_facts(answer,sources)
    assert len([f for f in facts.values() if f.get('required_comparison')])==4
    summary = resolve_summary(default_draft(facts),facts)
    assert len(summary)==3
    assert len({facts[s['fact_id']]['ref']['handle'] for s in summary})==2


@pytest.mark.parametrize('tie',[False,True])
def test_summary_never_calls_a_truncated_claim_subset_the_largest_displayed_value(tie):
    from railway_engine.rules.answer import answer_policy
    sources = []
    for index in range(3):
        source = result('stats_query'); source['handle']=str(uuid4())
        source['render_tables']['answer_context']=answer_policy()['context']|{'country_geos':[f'G{i}' for i in range(40)]}
        source['columns']=[c for c in source['columns'] if c['name']!='rank']
        rows = []
        for i in range(40):
            value = '39' if tie and index==2 and i==19 else str(i)
            row = deepcopy(source['data'][0]); row['row_id']=str(uuid4())
            row['values']={'geo':f'G{i}','period':'2025','value':value}
            row['cells']={'value':row['cells']['value']|{'value':value}}
            rows.append(row)
        source['data']=rows
        sources.append(source)
    pipeline = SimpleNamespace(highlight=(),not_applied=(),coverage=dict(expected=120,observed=120,missing=[]))
    answer, _ = answer_projection(pipeline,sources,[],status='completed')
    assert len(answer['claims'])==100
    facts = summary_facts(answer,sources)
    largest = [f for f in facts.values() if 'Largest observed' in f['values']['qualification']]
    assert largest and all(f['cell']['value']=='39' for f in largest)
    if tie:
        assert any('Joint largest' in f['values']['qualification'] and f['ref']['handle']==sources[2]['handle']
            for f in facts.values())
