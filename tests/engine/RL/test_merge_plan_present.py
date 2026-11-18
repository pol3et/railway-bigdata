"""The plan, budget and presentation guarantees survive their shared seams."""
import asyncio

from railway_engine.ask.compile import CompileError
from railway_engine.runtime.loop.measures import measure
from tests.engine.AP.fixtures import ask
from .intent_fixtures import requirement
from .test_agentic_planning import fixture, submit
from .test_present_measures import calculated, project


def test_deadline_partial_keeps_the_named_requested_output_failure(monkeypatch):
    value=ask(); value.update(steps=[],outputs=[{'show':'series'}],
        requested=[requirement('unit_scale',unit='MIO_T')])
    run,raw,turn,observation=fixture(monkeypatch,[submit(value)])
    turn.model_fits=lambda phase: False
    outcome=asyncio.run(run())
    assert outcome.partial_reason.startswith('REQUEST_COVERAGE')
    assert outcome.qualification and 'time' in outcome.qualification
    assert len(raw.calls)==1 and turn.repairs==0
    assert outcome.frozen.pipeline.ask['not_applied'][-1]['why']=='unsupported_operation'
    assert observation.record['checks'][0]['passed'] is False


def test_time_extrema_use_checked_measure_and_tied_years_in_version_two_summary():
    source=calculated('aggregate',{'fn':'min','across':'time','missing':'available'},value='96449',unit='THS_T')
    source['data'][0]['values']['extreme_periods']='2011, 2013'
    source['render_tables']['source_metadata']['caveats']=['Count uses observed cells.']
    answer,text=project(source)
    assert 'min across time' in text and '2011, 2013' in text
    assert 'Count uses observed cells.' in text
    assert 'min across time' in answer['claims'][0]['text']
    assert '2011, 2013' in answer['claims'][0]['text']


def test_scaled_display_retains_equivalent_native_precision():
    source=calculated('unit_scale',{'unit':'MIO_T'},value='96.162',unit='MIO_T')
    source['render_tables'].update(presentation_version=2,display_decimals=3)
    source['render_tables']['calculation']['operands'][0]['measure']={
        'label':'Rail freight tonnes','timing':'point','decimals':0}
    _,text=project(source)
    assert '96.162 million tonnes' in text
    assert measure(source)['decimals']==3


def test_saved_version_one_pair_summary_keeps_its_original_subject():
    from .test_present_measures import project
    from railway_engine.runtime.loop.summary import summary_facts, form_segments, resolve_summary
    from railway_engine.api.stream.display import resolve_display
    source=calculated('geo_difference',{'left':{'geo':'AT'},'right':{'geo':'HU'}},value='4271',unit='MIO_PKM')
    source['render_tables']['calculation'].pop('parameters')
    source['render_tables']['pipeline_operation']='geo_difference'
    source['data'][0]['values'].pop('geo')
    source['data'][0]['values'].update(geo_left='AT',geo_right='HU')
    answer,_=project(source)
    facts=summary_facts(answer,[source],legacy=True)
    assert next(iter(facts.values()))['values']['subject']=='Austria minus Hungary'
    draft={'version':'summary-draft/1','sentences':[dict(fact_id=next(iter(facts)),form='point',
        segments=form_segments('point',legacy=True))]}
    answer['summary']=dict(version='statistics-summary/1',source='fallback',draft=draft,
        sentences=resolve_summary(draft,facts,legacy=True))
    assert resolve_display(answer,lambda handle:source)['summary']==answer['summary']
