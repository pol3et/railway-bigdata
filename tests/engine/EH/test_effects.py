"""U7–U9: structure survives identity changes; material data never disappears."""
from copy import deepcopy
import json
from pathlib import Path
import pytest

ROOT=Path(__file__).resolve().parents[3]

def snapshot():
    from test_reset import recipe
    query=json.loads(recipe()['widgets'][0]['state_json'])['query']
    view=json.loads((ROOT/'tests/fixtures/VW/line.json').read_text())['view']
    spec=dict(schema_version=2,id='00000000-0000-4000-8000-000000000031',version=1,parent_version=None,
        title='Passenger traffic',sources=[dict(id='source',handle='h1',label='Series',query_ref=dict(tool='stats_query',arguments=query),known_from='2026-11-16T00:00:00Z',snapshot_hash='a'*64)],
        params=[],steps=[],view=view,controls=[],interactions=[],annotations=[],
        layout_hints=dict(min_cols=2,min_rows=2,pref_cols=6,pref_rows=4,aspect=None,compact_preset=None,compact_below_cols=None),
        provenance=dict(run_id=None,spec_hash='a'*64,data_hash='a'*64,metadata_hash='a'*64,executor='synthetic/1',computed_at='2026-11-16T00:00:00Z',source_handles=['h1'],lineage_root='h2',coverage=[],warnings=[]))
    return dict(widget_id=spec['id'],version=1,spec=spec,operation='create')

class Resolver:
    def result(self,handle):
        return dict(columns=[dict(name='series',data_type='string'),dict(name='period',data_type='string'),dict(name='value',data_type='decimal',unit_code='MIO_PKM')],
            data=[dict(row_id='r1',values=dict(series='HU-series',period='2023',value='12.50'),cells={'value':dict(value='12.50',value_status='observed',cell_flags=[])},evidence_ids=['pinned-evidence'])],
            lineage=[dict(output_row_key='r1',input_record_id='pinned-record',role='value',step_id=None,decision_id=None)])

def normal(before,after,resolver=None):
    from railway_engine.evaluation.checkpoint.effects import normalise_effects
    return normalise_effects(before,after,aliases={},resolver=resolver or Resolver())

def test_renamed_widgets_handles_sources_and_rows_equal():
    first=snapshot();second=deepcopy(first)
    second['widget_id']=second['spec']['id']='00000000-0000-4000-8000-000000000099'
    second['spec']['sources'][0].update(id='other',handle='different',snapshot_hash='b'*64)
    second['spec']['view']['slots']['source_id']='other'
    second['spec']['provenance'].update(source_handles=['different'],lineage_root='changed',computed_at='2026-11-17T00:00:00Z',run_id=second['widget_id'],data_hash='c'*64)
    class Renamed(Resolver):
        def result(self,handle):
            r=super().result(handle);r['data'][0]['row_id']='random';r['lineage'][0]['output_row_key']='random';return r
    assert normal([], [first])==normal([], [second], Renamed())

@pytest.mark.parametrize('field,value',[('series','AT-series'),('period','2022'),('value','-12.50')])
def test_wrong_series_period_or_value_is_material(field,value):
    class Wrong(Resolver):
        def result(self,handle):
            r=super().result(handle);r['data'][0]['values'][field]=value;return r
    assert normal([],[snapshot()])!=normal([],[snapshot()],Wrong())

def test_status_and_flags_are_material():
    class Wrong(Resolver):
        def result(self,handle):
            r=super().result(handle);r['data'][0]['cells']['value'].update(value_status='suppressed',cell_flags=['break']);return r
    assert normal([],[snapshot()])!=normal([],[snapshot()],Wrong())

def test_order_and_duplicate_edits_retained():
    a=snapshot();b=deepcopy(a);b.update(version=2,operation='annotate');b['spec'].update(version=2,parent_version=1)
    c=deepcopy(b);c.update(version=3);c['spec'].update(version=3,parent_version=2)
    assert len(normal([],[a,b,c]))==3
    assert normal([],[a,b])!=normal([],[a,b,c])

def test_unknown_spec_field_fails_closed():
    a=snapshot();a['spec']['hidden_effect']='bad'
    with pytest.raises(ValueError):normal([],[a])
