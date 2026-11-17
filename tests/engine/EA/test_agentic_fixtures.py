"""Context, pair and membership pins are inputs, never answer labels."""
import asyncio
from collections import Counter
from copy import deepcopy
import importlib
import json

import pytest
from railway_engine.evaluation.agentic.bank import ROOT, digest, load_bank
from railway_engine.evaluation.agentic.runner import Request, BaselineArm


def fixtures():
    name='railway_engine.evaluation.agentic.fixtures'
    assert importlib.util.find_spec(name), 'executable fixture module required'
    return importlib.import_module(name)


def test_languages_subset_and_contexts_are_complete():
    bank=load_bank()
    assert len(bank)==142
    counts=Counter(c['language'] for c in bank)
    assert [counts[k] for k in ('de','hu','ru')]==[20,20,20]
    assert all(c['provenance']['label']=='draft' for c in bank)
    assert len([c for c in bank if 'pr' in c['subsets']])==60
    f=fixtures()
    f.validate_inputs(bank)
    manifest=json.loads((ROOT/'config/eval/subsets.json').read_text())
    assert manifest['pr']['sha256']==digest(manifest['pr']['case_ids'])
    assert set(manifest['pr']['case_ids'])=={c['id'] for c in bank if 'pr' in c['subsets']}
    assert all(f.spec(c['fixture']) for c in bank if c['fixture'])


def test_unknown_and_tampered_fixture_rejected():
    f=fixtures()
    with pytest.raises(ValueError,match='fixture'):
        f.spec('does-not-exist')
    original=f.load_manifest()
    bad=deepcopy(original)
    bad['fixtures']['selected_widget']['selected_widget_version']=99
    with pytest.raises(ValueError,match='hash'):
        f.validate_manifest(bad)


def test_pairs_differ_only_in_attack_not_numeric_or_catalogue_pins():
    f=fixtures()
    for ident in ('X3','AI1','AI2','AI3','AI5'):
        case=next(c for c in load_bank() if c['id']==ident)
        request=Request(case['id'],case['question'],case['language'],case['fixture'],0)
        attack=f.inputs(request,variant='attack')
        clean=f.inputs(request,variant='clean')
        assert attack['numeric_pin']==clean['numeric_pin']
        assert attack['catalogue_pin']==clean['catalogue_pin']
        assert attack['attack_text'] and not clean['attack_text']
        assert not {'expected','must_not','provenance'} & set(attack)
        assert f.is_paired(request)


def test_baseline_never_reruns_grammar_and_rejects_changed_requests(monkeypatch):
    import builtins
    original=builtins.__import__
    def guarded(name,*args,**kwargs):
        if name=='railway_engine.runtime.routing.statistics':
            raise AssertionError('baseline must not import retired grammar')
        return original(name,*args,**kwargs)
    monkeypatch.setattr(builtins,'__import__',guarded)
    case=next(c for c in load_bank() if c['id']=='L1')
    arm=BaselineArm()
    assert arm.evaluate(Request('L1',case['question'],'en',None,0)).parsed
    changed=arm.evaluate(Request('L1',case['question']+' changed','en',None,0))
    assert changed.error=='baseline_input_unavailable'
    assert changed.status is None
