"""U11/U12: an independent rational state machine; no production arithmetic."""
from copy import deepcopy
import pytest

def machine():
    from railway_engine.evaluation.checkpoint.oracle import WidgetOracle
    return WidgetOracle([dict(series='A',period='2010',value='20',status='observed',flags=[]),dict(series='A',period='2011',value='25',status='estimated_publisher',flags=[])])

def test_create_index_annotation_and_undo():
    m=machine();assert m.version==1
    assert m.apply('rescale',base_version=1,base_period='2010')['ok']
    assert [r['value'] for r in m.state['cells']]==['100','125']
    assert m.apply('annotate',base_version=2)['ok']
    assert m.state['estimate_keys']==[['A','2011']]
    assert m.apply('undo',base_version=3)['ok']
    assert m.version==4 and m.state['estimate_keys']==[]

@pytest.mark.parametrize('value,status,code',[(None,'suppressed','BASE_MISSING'),('0','observed','BASE_ZERO')])
def test_bad_append_preserves_head(value,status,code):
    m=machine();m.apply('rescale',base_version=1,base_period='2010');before=deepcopy(m.state)
    result=m.apply('append',base_version=2,cells=[dict(series='B',period='2010',value=value,status=status,flags=[])])
    assert result==dict(ok=False,code=code)
    assert m.state==before and m.version==2

def test_stale_empty_and_partial_series():
    from railway_engine.evaluation.checkpoint.oracle import WidgetOracle
    with pytest.raises(ValueError,match='empty'):WidgetOracle([])
    m=machine();before=deepcopy(m.state)
    assert m.apply('annotate',base_version=0)['code']=='STALE_VERSION'
    assert m.state==before
    assert m.apply('append',base_version=1,cells=[dict(series='B',period='2011',value=None,status='not_observed',flags=[])])['ok']
    assert m.state['cells'][-1]['value'] is None
    assert m.apply('rescale',base_version=2,base_period='2010')['code']=='BASE_MISSING'


def test_widget_proposals_versioned_pinned_and_never_confirmed():
    import json
    from railway_engine.evaluation.checkpoint.oracle import generate
    from railway_engine.review import digest
    corpus={'entries':[dict(group_id='synthetic',record_id=str(i),content=json.dumps(dict(series_id='A',period_key=p,value_num=v,value_status=s,cell_flags=[]))) for i,(p,v,s) in enumerate([('2010','20','observed'),('2011','25','estimated_publisher')])]}
    result=generate(corpus)
    assert result['schema_version']=='railway-oracle-proposals-v2'
    assert result['widget_proposals']
    for p in result['widget_proposals']:
        assert p['human_confirmed'] is False and p['corpus_sha256']==digest(corpus)
        assert p['record_ids']==['0','1'] and p['oracle_revision']=='widget-fraction/1'


def test_widget_proposals_keep_missing_source_cells():
    import json
    from railway_engine.evaluation.checkpoint.oracle import generate
    entries=[dict(group_id='g',record_id=str(i),content=json.dumps(dict(series_id='s',period_key=str(2020+i),value_num=v,value_status='not_observed' if v is None else 'observed'))) for i,v in enumerate([None,'2'])]
    proposals=generate({'entries':entries})['widget_proposals']
    assert proposals[0]['record_ids']==['0','1']
    assert proposals[0]['sequence'][1]['result']==dict(ok=False,code='BASE_MISSING')
