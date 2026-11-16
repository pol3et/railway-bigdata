"""Offline configuration-only acquisition and immutable job bindings."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path

import pytest

FIXTURE = Path(__file__).resolve().parents[2] / 'fixtures/A/station_counts'


def package():
    return json.loads((FIXTURE / 'manifest.json').read_text())


def test_explicit_recipe_discovers_without_dataset_code():
    from railway_engine.acquisition.stats.recipes import validate_package
    recipe, profile, captures = validate_package(package())
    assert profile.config['dataset'] == 'station_counts'
    refs = recipe.discover()
    assert [r['item_key'] for r in refs] == ['station_counts:data']
    assert refs[0]['url'] == 'https://statistics.example.invalid/stations.csv'
    assert profile.full_digest == recipe.config['profile_digest']
    assert captures['station_counts:data']['sha256'] == hashlib.sha256((FIXTURE / 'data.csv').read_bytes()).hexdigest()


@pytest.mark.parametrize('fault', ['digest', 'expression', 'host', 'wildcard', 'duplicate', 'profile', 'metadata'])
def test_recipe_and_package_fail_closed(fault):
    from railway_engine.acquisition.stats.recipes import validate_package
    p = package()
    if fault == 'digest': p['recipe']['profile_digest'] = 'f' * 64
    elif fault == 'expression': p['recipe']['requests'][0]['expression'] = 'eval()'
    elif fault == 'host': p['recipe']['requests'][0]['url'] = 'http://statistics.example.invalid/stations.csv'
    elif fault == 'wildcard': p['recipe']['requests'][0]['media_types'] = ['*/*']
    elif fault == 'duplicate': p['captures'] += deepcopy(p['captures'])
    elif fault == 'profile': p['profile']['population_note'] = 'unreviewed'
    elif fault == 'metadata': p['recipe']['requests'][0]['role'] = 'structure'
    with pytest.raises(ValueError): validate_package(p)


def test_recipe_media_policy_is_source_and_exact_resource_scoped():
    from railway_engine.acquisition.stats.recipes import validate_package, media_policy
    recipe, _, _ = validate_package(package())
    policy = media_policy([recipe])
    url = recipe.discover()[0]['url']
    source = recipe.config['source']['source_key']
    assert policy(source, url) == {'text/csv', 'application/octet-stream'}
    for key, target in [(source, url.replace('https:', 'http:')), ('other', url),
                        (source, url.replace('.invalid', '.evil')), (source, url + '/other'),
                        (source, url.replace('.invalid/', '.invalid:444/'))]:
        assert policy(key, target) == set()


def test_media_policy_normalizes_host_like_gateway_without_dns():
    from railway_engine.acquisition.stats.recipes import validate_package, media_policy
    p = package()
    p['recipe']['requests'][0]['url'] = 'https://STATISTICS.example.invalid./stations.csv'
    recipe, _, _ = validate_package(p)
    assert 'application/octet-stream' in media_policy([recipe])('synthetic-stations', 'https://statistics.example.invalid/stations.csv')


def test_manifest_resolves_digest_snapshot_without_current_registry(monkeypatch):
    from railway_engine.acquisition.stats.recipes import validate_package
    from railway_engine.acquisition.stats.binding import input_body, profile_from_manifest
    from railway_engine.acquisition.stats import registry
    recipe, profile, captures = validate_package(package())
    body = input_body(recipe, profile, captures)
    monkeypatch.setattr(registry, 'get_profile', lambda *_: pytest.fail('mutable dataset lookup'))
    monkeypatch.setattr(registry, 'PROFILES', registry.ProfileRegistry([]))
    assert profile_from_manifest(body).full_digest == profile.full_digest
    changed = deepcopy(body)
    changed['recipe']['settings']['profile']['population_note'] = 'tampered'
    with pytest.raises(ValueError): profile_from_manifest(changed)


def test_recipe_profile_metadata_dependencies_are_exact():
    from railway_engine.acquisition.stats.recipes import validate_package
    p = package()
    p['profile']['metadata_hashes'] = ['a' * 64]
    from railway_engine.acquisition.stats.registry import Profile
    p['recipe']['profile_digest'] = Profile.from_config(p['profile']).full_digest
    with pytest.raises(ValueError, match='metadata'): validate_package(p)


@pytest.mark.parametrize('fault', [None, 'dsd_version', 'flow_version', 'missing_concept', 'unknown_code'])
def test_sdmx_recipe_resolves_only_exact_retained_structure(fault):
    from railway_engine.acquisition.stats.recipes import Recipe, decode_recipe
    from railway_engine.acquisition.stats.registry import get_profile, Profile
    from tests.engine.A.oracle import MANIFEST, metadata
    item = next(e for e in MANIFEST['metadata'] if e['item_key'] == 'rail_pa_total:structure')
    raw = metadata(item)
    if fault == 'missing_concept':
        raw = raw.replace(b'<s:ConceptScheme ', b'<s:UnknownScheme ').replace(b'</s:ConceptScheme>', b'</s:UnknownScheme>')
        assert raw != metadata(item)
    sha = hashlib.sha256(raw).hexdigest()
    config = get_profile('rail_pa_total').config
    config['metadata_hashes'] = [sha]
    profile = Profile.from_config(config)
    r = package()['recipe']
    r.update(dataset='rail_pa_total', profile_digest=profile.full_digest, completeness=config['completeness'],
             sdmx=dict(dataflow=dict(agency='ESTAT', id='RAIL_PA_TOTAL', version='1.0'),
                       structure=dict(agency='ESTAT', id='RAIL_PA_TOTAL', version='60.0')))
    r['requests'][0]['item_key'] = 'rail_pa_total:data'
    r['requests'].append(dict(item_key='rail_pa_total:structure', role='structure',
                             url='https://statistics.example.invalid/structure.xml', params={},
                             media_types=['application/xml'], sha256=sha))
    if fault == 'dsd_version': r['sdmx']['structure']['version'] = '59.0'
    if fault == 'flow_version': r['sdmx']['dataflow']['version'] = 'latest'
    recipe = Recipe.from_config(r, profile)
    raw_data = (FIXTURE.parent / 'annual.csv').read_bytes()
    if fault == 'unknown_code': raw_data = raw_data.replace(b',HU,', b',XX,')
    if fault:
        with pytest.raises(ValueError): decode_recipe(raw_data, {sha: raw}, profile, recipe)
    else:
        assert decode_recipe(raw_data, {sha: raw}, profile, recipe).cells
