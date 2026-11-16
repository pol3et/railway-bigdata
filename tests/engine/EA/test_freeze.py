"""U1-U5: complete pins, deterministic schedule, immutable authenticated gates."""
from copy import deepcopy
import pytest
from railway_engine.evaluation.checkpoint import runner
from railway_engine.evaluation.checkpoint.contracts import load_json
from railway_engine.review import digest

def test_manifest_contract_and_interleaving(suite, manifest):
    from railway_engine.evaluation.checkpoint.freeze import validate_manifest, build_manifest
    validate_manifest(manifest)
    assert len(manifest['schedule']) == 9
    for repeat in range(1,4):
        assert {r['arm'] for r in manifest['schedule'] if r['repeat']==repeat} == {'lexical','bounded','engine'}
    assert manifest == build_manifest(suite,model_identity=manifest['model_identity'],
        qualification_sha256='a'*64,capabilities=manifest['capabilities'])

@pytest.mark.parametrize('field,value',[('arms',[]),('cases',[]),('start_states',{}),('corpus_sha256','bad'),('repeats',0)])
def test_missing_frozen_inputs_rejected(manifest,field,value):
    from railway_engine.evaluation.checkpoint.freeze import validate_manifest
    manifest[field]=value
    with pytest.raises(ValueError):validate_manifest(manifest)

def test_divergent_schedule_and_capabilities_rejected(manifest):
    from railway_engine.evaluation.checkpoint.freeze import validate_manifest
    manifest['schedule'].append(deepcopy(manifest['schedule'][0]))
    with pytest.raises(ValueError,match='schedule'):validate_manifest(manifest)

def test_boolean_cannot_open_final_gate(suite):
    suite['cases'][0].update(pool='golden_core',set_role='sealed_final')
    with pytest.raises(ValueError,match='sealed|gate'):
        runner.validate_suite(suite,final_gate=True)

def test_start_registry_preserves_each_case(suite):
    from railway_engine.evaluation.checkpoint.freeze import start_states
    other=dict(suite['start_state'],history=[{'role':'user','text':'prior'}])
    suite['start_states']={digest(suite['start_state']):suite.pop('start_state'),digest(other):other}
    suite['cases'][0]['start_state_sha256']=digest(other)
    runner.validate_suite(suite)
    assert start_states(suite)[digest(other)] == other

def test_json_duplicate_and_size_guard():
    with pytest.raises(ValueError,match='duplicate'):load_json('{"x":1,"x":2}')
    with pytest.raises(ValueError,match='20 MiB'):load_json(' '*(20*1024*1024+1))

def test_different_arm_retrieval_cannot_freeze(suite):
    from railway_engine.evaluation.checkpoint.freeze import build_manifest
    suite['arms'][1]['config']['retrieval_sha256']='f'*64
    with pytest.raises(ValueError,match='retrieval'):
        build_manifest(suite,model_identity={'profile':'course','model_id':'Qwen-synthetic'},qualification_sha256='a'*64,
            capabilities={a['id']:{suite['cases'][0]['case_id']:False} for a in suite['arms']})

def test_unregistered_contract_edit_invalidates_freeze(manifest,monkeypatch):
    from railway_engine.evaluation.checkpoint import freeze
    original=freeze.load_json
    def changed(path):
        value=original(path)
        if str(path).endswith('contracts/digest.json'):
            value=deepcopy(value);value['files']['contracts/schema/answer.schema.json']='f'*64
        return value
    monkeypatch.setattr(freeze,'load_json',changed)
    with pytest.raises(ValueError,match='contract'):freeze.verify_implementation(manifest)
