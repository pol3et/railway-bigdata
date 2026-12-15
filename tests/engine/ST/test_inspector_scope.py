"""Country/unit in publisher profiles need not appear in raw CSV keys."""
from copy import deepcopy
import pytest
from railway_engine.api.stream.store import Store
import json
from pathlib import Path
from railway_engine.acquisition.stats.registry import Profile
from railway_engine.acquisition.stats.recipes import Recipe
from railway_engine.acquisition.stats.binding import input_body


@pytest.mark.parametrize('key,geo,unit', [
    ({'Period, year':'2025'}, 'HU', 'KM'),
    ({'Period, year':'2025','geo':'AT','unit':'M'}, 'AT', 'M'),
])
def test_inspect_preserves_selector_scope_and_fills_missing_profile_constants(key, geo, unit):
    root=Path(__file__).resolve().parents[3]/'config/statistics/sza0030'
    profile=Profile.from_config(json.loads((root/'profile.json').read_text()))
    recipe=Recipe.from_config(json.loads((root/'recipe.json').read_text()),profile)
    captures={r['item_key']:{'sha256':r['sha256'] or 'a'*64} for r in recipe.config['requests']}
    manifest=input_body(recipe,profile,captures)
    capture=dict(selector_type='csv_cell',selector=dict(key=key,column='of which: length of railway operated total'),
        observation=dict(period_key='2025',value_num='7353'),artifact_sha='a'*64,
        evidence_id='00000000-0000-4000-8000-000000000001',edition_id='00000000-0000-4000-8000-000000000002',
        reading_id='00000000-0000-4000-8000-000000000003',fetch_id='00000000-0000-4000-8000-000000000004')
    class Fixture(Store):
        def __init__(self): self.scope={}
        def call(self,name,*args,**kwargs):
            if name=='stream_inspect': return dict(captures=[deepcopy(capture)])
            if name=='stream_source_target': return dict(statistics_binding=dict(manifest=manifest,dataset='sza0030'))
            raise AssertionError(name)
        def details(self,run): return dict(guards=[])
        def read(self,run): return dict(events=[])
    result=Fixture().inspect('00000000-0000-4000-8000-000000000005',capture['evidence_id'])
    assert result['captures'][0]['observation']==dict(period_key='2025',value_num='7353',geo=geo,unit=unit)
