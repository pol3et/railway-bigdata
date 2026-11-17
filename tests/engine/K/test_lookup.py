"""A1 retrieval proof; all coverage data here is explicitly synthetic."""
from copy import deepcopy
import json
from pathlib import Path

import pytest

from test_catalogue_service import catalogue

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture
def lookup(catalogue):
    from railway_engine.catalogue.lookup import CatalogueLookup
    return CatalogueLookup(catalogue.snapshot)


@pytest.mark.parametrize('text,target,match', [
    ('australia', 'AU', 'exact_name'), ('iceland', 'IS', 'exact_name'),
    ('island', 'IS', 'exact_name'), ('hungurary', 'HU', 'inflected_or_similar'),
])
def test_geo_lookup(lookup, text, target, match):
    candidates = lookup.catalogue_search(text, 'geo')
    assert candidates[0]['id'] == target
    assert candidates[0]['evidence']['match'] == match
    if target in ('AU', 'IS'):
        assert candidates[0]['held'] is False
    if target == 'AU':
        austria = next(c for c in candidates[1:] if c['id'] == 'AT')
        assert austria['evidence']['match'] == 'inflected_or_similar'


@pytest.mark.parametrize('text,target', [
    ('Венгрии', 'HU'), ('Magyarországon', 'HU'), ('Ungarn', 'HU'), ('Österreichs', 'AT'),
])
def test_inflected_recall_top_three(lookup, text, target):
    assert target in [c['id'] for c in lookup.catalogue_search(text, 'geo')[:3]]


@pytest.mark.parametrize('text', ['all countries', 'alle Länder', 'все страны'])
def test_set_names(lookup, text):
    assert lookup.catalogue_search(text, 'geo_set')[0]['id'] == 'all_reporting'


@pytest.mark.parametrize('text,target', [('passenger kilometres', 'rail.passenger_km'),
    ('pasengers', 'rail.passengers'), ('frieght', 'rail.freight_tonnes')])
def test_metric_names(lookup, text, target):
    assert lookup.catalogue_search(text, 'metric')[0]['id'] == target


def test_two_letter_code_case_and_normalization(lookup):
    assert lookup.catalogue_search('AT', 'geo')[0]['evidence']['match'] == 'exact_code'
    assert all(c['evidence']['match'] != 'exact_code' for c in lookup.catalogue_search('at', 'geo'))
    assert lookup.catalogue_search('Ｏ̈ＳＴＥＲＲＥＩＣＨ', 'geo')[0]['id'] == 'AT'


def test_determinism_and_no_auto_selection(lookup):
    first = lookup.catalogue_search('hungurary', 'geo')
    assert first == lookup.catalogue_search('hungurary', 'geo')
    assert len(first) == 8
    assert all(set(c) == {'id', 'label', 'held', 'evidence'} for c in first)
    assert lookup.catalogue_search('Synthetic publisher', 'publisher')[0]['id'] == 'fixture-publisher'


@pytest.fixture
def demo_snapshot(catalogue):
    snapshot = deepcopy(catalogue.snapshot)
    binding = next(b for b in snapshot['bindings'] if b['binding_key'] == 'eurostat.rail_pa_total.mio_pkm')
    geos = json.loads((ROOT / 'config/catalogue/geographies.json').read_text())['geographies']
    # 35 country series; 32 values in 2025; three aggregates also have values.
    codes = [g['code'] for g in geos if g['code'] not in ('MD', 'UA')]
    snapshot['series'] = [dict(id=g, dataset_id=binding['dataset_id'], frequency='A',
        dimensions=binding['native_filter'] | {'geo': g}) for g in codes]
    snapshot['observations'] = [dict(series_id=g, period_key=p,
        has_value=p == '2024' or g not in ('BE', 'ME', 'UK'),
        missing_reason=None if p == '2024' or g not in ('BE', 'ME', 'UK') else 'not_observed',
        flags=[], cell_flags=[]) for g in codes for p in ('2024', '2025')]
    return snapshot


def test_coverage_32_reporting_countries_and_missing(demo_snapshot):
    from railway_engine.catalogue.lookup import CatalogueLookup
    lookup = CatalogueLookup(demo_snapshot)
    result = lookup.catalogue_coverage('rail.passenger_km', None, 'all_reporting', '2025', '2025', 'A')
    assert len(result['members']) == 32
    assert result['cells_observed'] == 32
    assert len(result['countries']) == 35
    assert {g['geo'] for g in result['countries'] if not g['cells'][0]['has_value']} == {'BE', 'ME', 'UK'}
    assert result['binding_id'] == 'eurostat.rail_pa_total.mio_pkm'
    assert not any(g.startswith('EU') for g in result['members'])
    assert len(lookup.catalogue_coverage('rail.passenger_km', None, 'all_reporting', '2024', '2025', 'A')['members']) == 35
    assert result == lookup.catalogue_coverage('rail.passenger_km', None, 'all_reporting', '2025', '2025', 'A')


def test_eu_compositions_and_explicit_gaps(demo_snapshot):
    from railway_engine.catalogue.lookup import CatalogueLookup
    lookup = CatalogueLookup(demo_snapshot)
    def members(group):
        return lookup.catalogue_coverage('rail.passenger_km', None, group, '2025', '2025', 'A')['members']
    assert len(members('eu_members')) == 27
    assert 'UK' not in members('eu_members')
    assert 'UK' in members('eu28') and 'HR' not in members('eu27_2007')
    result = lookup.catalogue_coverage('rail.passenger_km', ['AT', 'BE'], None, '2025', '2025', 'A')
    assert result['members'] == ['AT', 'BE']
    assert result['cells_observed'] == 1


def test_config_validates_and_territories_are_complete():
    from railway_engine.catalogue.lookup import load_lookup_data
    data = load_lookup_data()
    territories = data['territories']['territories']
    assert len(territories) >= 249
    assert all(set(t['names']) == {'en', 'de', 'hu', 'ru'} for t in territories)
    assert next(t for t in territories if t['code'] == 'AU')['held'] is False


def test_snapshot_pins_lookup_data(catalogue):
    from railway_engine.catalogue.lookup import CatalogueLookup, load_lookup_data
    snapshot = deepcopy(catalogue.snapshot)
    snapshot['lookup_data'] = load_lookup_data()
    lookup = CatalogueLookup(snapshot)
    snapshot['lookup_data']['territories']['territories'].clear()
    assert lookup.catalogue_search('australia', 'geo')[0]['id'] == 'AU'


@pytest.mark.parametrize('change', [dict(geos=['EU27_2020'], geo_set=None),
    dict(geos=['XX'], geo_set=None), dict(geos=[], geo_set=None),
    dict(geos=['AT'], geo_set='all_reporting'), dict(geos=None, geo_set=None),
    dict(geo_set='unknown'), dict(period_from='2026', period_to='2025')])
def test_coverage_rejects_invalid_scope(lookup, change):
    from railway_engine.catalogue import CatalogueError
    args = dict(metric='rail.passenger_km', geos=None, geo_set='all_reporting',
                period_from='2025', period_to='2025', frequency='A') | change
    with pytest.raises(CatalogueError):
        lookup.catalogue_coverage(**args)


def test_empty_reporting_set_and_explicit_not_covered(demo_snapshot):
    from railway_engine.catalogue.lookup import CatalogueLookup
    lookup = CatalogueLookup(demo_snapshot)
    result = lookup.catalogue_coverage('rail.passenger_km', None, 'all_reporting', '2023', '2023', 'A')
    assert result['members'] == [] and result['cells_observed'] == 0
    result = lookup.catalogue_coverage('rail.passenger_km', ['AU'], None, '2025', '2025', 'A')
    assert result['countries'][0]['cells'] == [dict(period='2025', has_value=False, missing_reason='not_covered')]


def test_reporting_excludes_unaccepted_and_other_metric_values(demo_snapshot):
    from railway_engine.catalogue.lookup import CatalogueLookup
    snapshot = deepcopy(demo_snapshot)
    for b in snapshot['bindings']:
        if b['binding_key'] == 'eurostat.rail_pa_total.mio_pkm':
            b['status'] = 'proposed'
    result = CatalogueLookup(snapshot).catalogue_coverage('rail.passengers', None, 'all_reporting', '2025', '2025', 'A')
    assert result['members'] == [] and result['cells_observed'] == 0


def test_coverage_respects_binding_coverage_requirement(demo_snapshot):
    from railway_engine.catalogue.lookup import CatalogueLookup
    snapshot = deepcopy(demo_snapshot)
    b = next(b for b in snapshot['bindings'] if b['binding_key'] == 'eurostat.rail_pa_total.mio_pkm')
    other = b | dict(id='partial', binding_key='partial', dataset_id='partial', source_key='other')
    snapshot['bindings'].append(other)
    rule = next(r for r in snapshot['rules'] if r['binding_id'] == b['id'])
    snapshot['rules'].append(rule | dict(binding_id='partial', ordinal=0))
    snapshot['series'].append(dict(id='partial:AT', dataset_id='partial', frequency='A', dimensions=b['native_filter'] | {'geo': 'AT'}))
    # A partial binding's extra history must not displace the one covering both.
    snapshot['observations'] += [dict(series_id='partial:AT', period_key=str(y), has_value=True,
        missing_reason=None, flags=[], cell_flags=[]) for y in range(2000, 2026)]
    for o in snapshot['observations']:
        if o['series_id'] == 'HU' and o['period_key'] == '2025':
            o.update(has_value=False, missing_reason='suppressed')
    result = CatalogueLookup(snapshot).catalogue_coverage('rail.passenger_km', ['AT', 'HU'], None, '2025', '2025', 'A')
    assert result['binding_id'] == b['binding_key']
