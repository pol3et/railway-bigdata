from copy import deepcopy
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from railway_engine.api.stream.display import resolve_display
from railway_engine.runtime.routing.checks import claim_template
from tests.engine.RL.test_agentic_answer import result


@pytest.mark.parametrize('number', ['1234567.8900', '-1234567.8900', '0.00000000000000000001'])
@pytest.mark.parametrize('unit,label', [('THS_PAS','thousand passengers'), ('CUSTOM_UNIT','CUSTOM_UNIT')])
def test_plain_display_keeps_exact_value_and_unit_evidence(number, unit, label):
    source=result('stats_query')
    source['columns'][2]['unit_code']=unit
    row=source['data'][0]
    row['values']['value']=row['cells']['value']['value']=number
    claim=dict(id='claim', text=claim_template(source,row,'value').replace('{v1}',number),
        value_refs=[dict(ref='v1',handle=source['handle'],row_id=row['row_id'],column='value')],quote_refs=[],evidence_ids=row['evidence_ids'])
    original=deepcopy(source)
    display=resolve_display({'claims':[claim]},lambda _:source)
    segments=display['claims'][0]['segments']
    assert display['version']=='statistics-display/1'
    expected=number.replace('1234567','1,234,567')
    assert segments[1]['text']==expected
    assert segments[2]['text']==f' {label}.'
    assert segments[1]['cell']==row['cells']['value']
    assert segments[1]['unit_code']==unit
    assert source==original
    with pytest.raises(ValueError,match='Unchecked claim text'):
        resolve_display({'claims':[claim | {'text':claim['text']+' made up'}]},lambda _:source)


def test_display_schema_accepts_new_and_legacy_saved_segments():
    from railway_engine.api.stream import display as module
    schema=json.loads((Path(module.__file__).parent/'local.schema.json').read_text())['$defs']['Display']
    validate=Draft202012Validator(schema).validate
    legacy={'claims':[{'claim_id':'old','segments':[{'kind':'text','text':'Saved text'}]}]}
    validate(legacy)
    validate(legacy | {'version':'statistics-display/1'})


def test_gap_stream_projection_preserves_typed_reason_and_all_details():
    from railway_engine.api.stream.projection import client_part
    from tests.engine.RL.test_statistics_gaps import project, missing_result
    answer=project([missing_result(['2015','2016','2018'])])
    event=dict(seq=1,part_id='a:saved',type='data-answer',data=answer)
    gap=client_part(event)['data']['coverage'][0]['gap']
    assert gap['version']=='statistics-gap/1'
    assert gap['missingReason']=='suppressed'
    assert gap['bindingId']=='eurostat-passengers'
    assert [c['period'] for c in gap['cells']]==['2015','2016','2018']
    assert all(c['missingReason']=='suppressed' for c in gap['cells'])


@pytest.mark.parametrize('code', ['NO_EVIDENCE','MODEL_UNQUALIFIED','MODEL_UNAVAILABLE','UNSUPPORTED_FEATURE'])
def test_typed_limitations_and_legacy_answers_project_without_reinterpretation(code):
    from railway_engine.api.stream.projection import client_part
    from railway_engine.runtime.loop.limitations import statistics_limitation, limitation_answer
    answer=limitation_answer(statistics_limitation(code))
    event=dict(seq=1,part_id='a:saved',type='data-answer',data=answer)
    assert client_part(event)['data']['limitation']==answer['limitation']
    legacy={k:v for k,v in answer.items() if k!='limitation'}
    assert 'limitation' not in client_part(event | {'data':legacy})['data']
