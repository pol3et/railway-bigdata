from railway_engine.api.stream.display import resolve_display
from .fixtures import scoped, draft, uid


def test_display_native_without_calculation():
    scope,result=scoped()
    answer=draft(result,[dict(widget_id=uid('widget'),version=1)])
    answer['claims'][0]['text']=answer['claims'][0]['text'].replace('{v1}','123.450')
    display=resolve_display(answer,lambda h:result)
    segment=display['claims'][0]['segments'][1]
    assert segment['text']=='123.450' and segment['cell']==result['data'][0]['cells']['value']
    assert 'calculation' not in segment
