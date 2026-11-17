from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import importlib.util
import json

import pytest

from railway_engine.ask.compile import apply_patch
from railway_engine.calculations.contracts import validator
from .fixtures import ask, snapshot
from .remaining_fixtures import normalized, combined
from .safeguard_fixtures import compile_value, endpoint
from .test_safeguards import violations


def options_module():
    assert importlib.util.find_spec('railway_engine.rules.options'), 'Missing shared checked-option interface'
    from railway_engine.rules import options
    return options


def test_each_offered_option_has_a_pinned_output_coverage_certificate():
    api = options_module()
    for violation in compile_value().violations:
        options = api.options_from_violation(violation)
        assert len(options) == len(violation['fix_options'])
        for option in options:
            value = option.to_dict()
            validator('schema/rule-fix-option.schema.json').validate(value)
            coverage = value['coverage']
            assert 0 < coverage['usable_output_cells'] <= coverage['output_cells']
            plan = compile_value(apply_patch(ask(), value['patch']))
            assert value['pipeline_sha256'] == plan.sha256
            assert coverage['snapshot_sha256'] == plan.snapshot_sha256
            assert coverage['rules_sha256'] == plan.rules_sha256
            assert coverage['skill_sha256'] == plan.skill_sha256
            assert coverage['observed_cells'] == plan.coverage['observed']
            assert set(violation['fix_options'][0]) == {'id','label','patch','safe','generator','pipeline_sha256'}


@pytest.mark.parametrize('mutation', ['missing','extra','duplicate','negative','patch','hash','unsafe_complete'])
def test_bad_certificate_join_or_contents_are_rejected(mutation):
    api = options_module()
    v = deepcopy(next(v for v in compile_value().violations if v['fix_options']))
    entries = v['facts']['fix_option_coverage']
    if mutation == 'missing': entries.clear()
    elif mutation == 'extra': entries.append(dict(id='f'*16, coverage=deepcopy(entries[0]['coverage'])))
    elif mutation == 'duplicate': entries.append(deepcopy(entries[0]))
    elif mutation == 'negative': entries[0]['coverage']['observed_cells'] = -1
    elif mutation == 'patch': v['fix_options'][0]['patch'] = {'geos': []}
    elif mutation == 'hash': entries[0]['coverage']['snapshot_sha256'] = 'invalid'
    elif mutation == 'unsafe_complete':
        entries[0]['coverage'].update(status='complete', usable_output_cells=0)
    with pytest.raises(ValueError):
        api.options_from_violation(v)


def test_store_projection_is_the_existing_host_proof_shape():
    api = options_module()
    v = next(v for v in compile_value().violations if v['fix_options'])
    option = api.options_from_violation(v)[0]
    offer = api.to_store_offer(option, kind='alternative')
    assert offer['patch_format'] == 'ask-field-merge/1'
    assert offer['validation'] == 'compiled'
    from uuid import UUID
    UUID(offer['patch_id'])
    assert offer['proof'] == [dict(patch=option.patch, pipeline_sha256=option.pipeline_sha256,
                                  snapshot_sha256=option.coverage.snapshot_sha256,
                                  observed_cells=option.coverage.observed_cells)]
    from railway_engine.api.stream.ask_store import validate_publish
    from .fixtures import Q1
    validate_publish(compile_value(), {'question':Q1,'trusted_context':{}}, [offer])


def test_coverage_checks_requested_outputs_and_zero_bases():
    api = options_module()
    value, question = normalized()
    value['geos'] = [value['geos'][0]]
    value['outputs'] = [{'show':'step','step':0}]
    data = snapshot()
    for year in range(2010, 2015): endpoint(data,'HU',str(year),value_num='0')
    for v in violations(value, data, question=question):
        for option in api.options_from_violation(v):
            patched = apply_patch(value, option.patch)
            assert not any(s['op'] == 'change.pct' for s in patched['steps'])
            assert option.coverage.usable_output_cells > 0


def test_options_are_deterministic_and_isolated_across_concurrent_compilation():
    api = options_module()
    value, question = normalized()
    data = snapshot()
    before = deepcopy((value, data))
    def run(_):
        return [o.to_dict() for v in violations(value, data, question=question) for o in api.options_from_violation(v)]
    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(run, range(3)))
    assert results[0] and results[0] == results[1] == results[2]
    assert (value, data) == before


def test_shared_checked_options_recompiles_instead_of_trusting_supplied_certificates():
    api = options_module()
    from railway_engine.ask.catalogue import ReferenceData
    from .fixtures import TERRITORIES
    value, question = normalized()
    data = snapshot()
    original = violations(value, data, question=question)
    for v in original:
        v['fix_options'] = []
        v['facts'].pop('fix_option_coverage', None)
    result = api.checked_options(value, original, snapshot=data, question=question,
                                 reference=ReferenceData(territories=TERRITORIES), trusted_context={}, skill=None)
    assert result and all(o.coverage.observed_cells > 0 for o in result)


def test_combined_search_is_bounded_and_returns_no_duplicate_patches(monkeypatch):
    api = options_module()
    import importlib
    compiler = importlib.import_module('railway_engine.ask.compile')
    original = compiler._compile_ask
    candidates = []
    def observed(*args, **kwargs):
        if kwargs.get('_options') is False: candidates.append(1)
        return original(*args, **kwargs)
    monkeypatch.setattr(compiler, '_compile_ask', observed)
    value, question = combined()
    found = violations(value, question=question)
    assert len(candidates) <= 32
    for v in found:
        options = api.options_from_violation(v)
        assert len(options) <= 4
        assert len({o.id for o in options}) == len(options)
