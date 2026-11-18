import importlib
from pathlib import Path
import pytest


def module(name):
    path=Path(__file__).resolve().parents[3]/'src/railway_engine/api/stream'/f'{name}.py'
    assert path.is_file(), f'ST {name} is not implemented'
    return importlib.import_module('railway_engine.api.stream.'+name)


def test_client_mapping_preserves_nested_contracts():
    projection=module('projection')
    e=dict(seq=7,part_id='r:run',type='data-run',data=dict(status='completed',finish_reason='answered',
        widget_ids=[],latency_ms=12,first_widget_ms=None,spend_micros=0,budget='settled'))
    part=projection.client_part(e)
    assert part==dict(id='r:run',type='data-run',data=dict(status='completed',finishReason='answered',
        widgetIds=[],latencyMs=12,firstWidgetMs=None,spendMicros=0,budget='settled'))
    assert 'id: 7\n' in projection.sse(e) and '"seq"' not in projection.sse(e)


def test_invalid_event_never_projects():
    with pytest.raises(Exception): module('projection').client_part(dict(seq=1,part_id='x',type='data-answer',data={}))


def test_safe_terminal_failure_detail_projects_without_changing_old_events():
    detail = dict(exception_class='ModelUnavailable', message='Request exceeds conservative input capacity')
    event = dict(seq=1, part_id='r:run', type='data-run', data=dict(status='failed',
        finish_reason='MODEL_UNAVAILABLE', widget_ids=[], latency_ms=1,
        first_widget_ms=None, spend_micros=0, budget='settled', failure_detail=detail))
    part = module('projection').client_part(event)
    assert part['data']['failureDetail'] == dict(exceptionClass=detail['exception_class'], message=detail['message'])


def test_unicode_quote_is_resolved_on_server():
    fn=module('display').resolve_quote
    assert fn(dict(passage_id='p',text='A😀BC',start=10,end=14,display='full'),dict(passage_id='p',start=11,end=13))=='😀B'
    with pytest.raises(ValueError): fn(dict(passage_id='p',text='A😀BC',start=10,end=14,display='link_only'),dict(passage_id='p',start=11,end=13))


def test_bound_display_rejects_forged_value():
    from railway_engine.runtime.routing.checks import claim_template
    result=dict(kind='analysis',columns=[dict(name='difference',unit_code='MIO_PKM')],
        render_tables=dict(label='Passenger distance',calculation=dict(arguments=dict(recipe='difference',from_period='2010',to_period='2014'))),
        data=[dict(row_id='AT',values=dict(geo='AT',difference='1718'),evidence_ids=['e1','e2'],cells={'difference':{'value':'1718'}})])
    claim=dict(id='change-AT',text=claim_template(result,result['data'][0],'difference').replace('{v1}','1718'),
        value_refs=[dict(ref='v1',handle='h',row_id='AT',column='difference')],quote_refs=[],evidence_ids=['e1','e2'])
    resolved=module('display').resolve_display({'claims':[claim]},lambda h:result)
    assert resolved['claims'][0]['segments'][1]['text']=='1,718'
    assert resolved['claims'][0]['segments'][1]['cell']['value']=='1718'
    assert resolved['claims'][0]['segments'][1]['unit_code']=='MIO_PKM'
    assert resolved['claims'][0]['segments'][1]['evidence_ids']==['e1','e2']
    with pytest.raises(ValueError): module('display').resolve_display({'claims':[claim | {'text':'AT change was 999'}]},lambda h:result)


def test_limits_before_admission():
    fn=module('http').validate_request
    from uuid import uuid4
    req=dict(conversation_id=str(uuid4()),client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Compare rail passengers'),selection=[],answer_to=None,report_id=None)
    fn(req)
    for text in ('','   ','x'*20001):
        with pytest.raises(ValueError): fn(req | {'message':req['message'] | {'text':text}})

    selection=dict(kind='point',widget_id=str(uuid4()),version=1,render_hash='0'*64,row_ids=[str(i) for i in range(257)],keys={},column='value',range=None,passage_id=None,char_span=None)
    with pytest.raises(ValueError): fn(req | {'selection':[selection]})


def test_runtime_missing_is_distinct(monkeypatch):
    adapter=module('runtime_adapter')
    def missing(name): raise ModuleNotFoundError(name=name)
    monkeypatch.setattr(adapter.importlib,'import_module',missing)
    with pytest.raises(adapter.RuntimeUnavailable,match='RUNTIME_NOT_INSTALLED'): adapter.select_runtime('engine')
    def dependency(name): raise ModuleNotFoundError(name='third_party_dependency')
    monkeypatch.setattr(adapter.importlib,'import_module',dependency)
    with pytest.raises(ModuleNotFoundError): adapter.select_runtime('engine')
