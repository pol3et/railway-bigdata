from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID

import pytest

from railway_engine.api.stream.display import resolve_display
from railway_engine.calculations.contracts import validator


def result(kind='analysis'):
    ident=lambda n:str(UUID(int=n))
    def cell(value,reason=None):
        return dict(value=value,value_status='observed' if value is not None else None,missing_reason=reason,
                    missing_detail=None,flags=[],cell_flags=[])
    return dict(handle=ident(1),kind=kind,
        columns=[dict(name='geo',data_type='string',unit_code=None),dict(name='period',data_type='string',unit_code=None),
                 dict(name='value',data_type='decimal',unit_code='THS_PAS'),dict(name='rank',data_type='decimal',unit_code='1')],
        data=[dict(row_id=ident(2),values=dict(geo='AT',period='2025',value='100',rank='1'),
                   cells=dict(value=cell('100'),rank=cell('1')),evidence_ids=[ident(4)]),
              dict(row_id=ident(3),values=dict(geo='HU',period='2025',value=None,rank=None),
                   cells=dict(value=cell(None,'not_observed'),rank=cell(None,'not_observed')),evidence_ids=[ident(5)])],
        render_tables=dict(label='Rail passengers',source_metadata=dict(value_field='value'),pipeline_sha256='a'*64))


def test_answer_claims_only_resolve_persisted_cells_and_keep_missing_coverage():
    from railway_engine.runtime.loop.publication import answer_projection
    source=result()
    pipeline=SimpleNamespace(highlight=('AT',),not_applied=(),coverage=dict(expected=2,observed=1,
        missing=[dict(geo='HU',period='2025',reason='not_observed',path='/sources/s1')]))
    answer,focus=answer_projection(pipeline,[source],[],status='partial')
    validator('schema/answer.schema.json').validate(answer)
    display=resolve_display(answer,lambda handle:source)
    assert len(answer['claims'])==2 and len(focus)==2
    assert all(c['id'] in focus for c in answer['claims'])
    assert 'HU' in str(answer['coverage']) and '2025' in str(answer['coverage'])
    assert [segment['text'] for c in display['claims'] for segment in c['segments'] if segment['kind']=='value']==['100','1']
    assert not any('None' in c['text'] for c in answer['claims'])


def test_claim_limit_is_disclosed_and_full_results_are_not_changed():
    from railway_engine.runtime.loop.publication import answer_projection
    source=result();base=source['data'][0]
    source['data']=[deepcopy(base)|dict(row_id=str(UUID(int=i+10))) for i in range(60)]
    original=deepcopy(source)
    pipeline=SimpleNamespace(highlight=(),not_applied=(),coverage=dict(expected=60,observed=60,missing=[]))
    answer,_=answer_projection(pipeline,[source],[],status='completed')
    assert len(answer['claims'])==100 and answer['limitations']
    assert source==original


@pytest.mark.parametrize('damage',['pipeline','kind'])
def test_publication_refuses_a_persisted_result_from_another_pipeline(damage):
    import asyncio,time
    from railway_engine.runtime.loop.publication import StatisticsPublisher
    from railway_engine.runtime.loop.ports import TurnFailure
    from railway_engine.runtime.loop.turn_state import BudgetedPorts,TurnState
    source=result();source['render_tables']['manifest_handle']='manifest'
    if damage=='kind':source['kind']='stats_query'
    raw=SimpleNamespace(check=lambda reserve=0:None,result=lambda ctx,handle:source)
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    ports=BudgetedPorts(raw,turn)
    pipeline=SimpleNamespace(sha256=('b' if damage=='pipeline' else 'a')*64,outputs=[{'show':'step','step':0}])
    frozen=SimpleNamespace(pipeline=pipeline,manifest_handle='manifest')
    stored=SimpleNamespace(sources=[],steps=[dict(handle=source['handle'],table=source['data'],columns=source['columns'])],references=[])
    with pytest.raises(TurnFailure) as error:
        asyncio.run(StatisticsPublisher(ports).publish_statistics({},frozen,stored,turn=turn))
    assert error.value.code=='CHECK_FAILED:persisted_output:result_mismatch'


def test_single_selected_point_uses_supported_table_and_native_only_key_number():
    from railway_engine.runtime.loop.publication import statistics_presets
    from railway_engine.tools.workspace.service import check_preset
    native=result('stats_query')
    native['data']=native['data'][:1]
    assert statistics_presets(native)==['key_number']
    checked=deepcopy(native)
    checked['kind']='analysis'
    checked['render_tables']['pipeline_operation']='select_point'
    assert statistics_presets(checked)==['table']
    check_preset(checked,'table')
    checked['render_tables']['pipeline_operation']='rank'
    assert statistics_presets(checked)==['bar','table']
