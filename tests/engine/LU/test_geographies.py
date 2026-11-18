import json
from pathlib import Path
import pytest
from railway_engine.catalogue.reference import reference_config
from railway_engine.catalogue.lookup import CatalogueLookup,load_lookup_data
from tests.engine.AP.fixtures import snapshot
from tests.engine.LU.fixtures import candidates

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.parametrize('name,code', [('Germany','DE'),('Deutschland','DE'),('Németország','DE'),('France','FR'),('Franciaország','FR'),('Ελλάδα','EL'),('United Kingdom','UK'),('Nederland','NL')])
def test_retained_geography_names_resolve(name, code):
    data=snapshot();data['lookup_data']=load_lookup_data()
    matches=CatalogueLookup(data,require_pinned=True).catalogue_search(name,kind='geo')
    assert any(item['id']==code for item in matches)


def test_every_reviewed_geo_has_english_and_code_terms():
    geos=json.loads((ROOT/'config/catalogue/geographies.json').read_text())['geographies']
    terms=reference_config()['tables']['term']
    for geo in geos:
        assert any(t['target_key']==geo['code'] and t['term']==geo['code'] for t in terms)
        for name in geo['names']['en']:
            assert any(t['target_key']==geo['code'] and t['term']==name for t in terms)
    assert len({g['code'] for g in geos})==40
