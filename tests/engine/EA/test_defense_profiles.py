"""R9 profile admission preserves the independent case/receipt boundary."""
import json
from pathlib import Path
import pytest
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[3]

@pytest.mark.parametrize('profile',['course','hosted','openai-compatible'])
def test_final_freeze_admits_explicit_live_identity(profile):
    schema=json.loads((ROOT/'contracts/schema/evaluation-freeze.schema.json').read_text())
    Draft202012Validator(schema['properties']['model_identity']).validate(dict(profile=profile,model_id='independently-configured'))

def test_scripted_cannot_open_final_identity():
    schema=json.loads((ROOT/'contracts/schema/evaluation-freeze.schema.json').read_text())
    assert list(Draft202012Validator(schema['properties']['model_identity']).iter_errors(dict(profile='scripted',model_id='scripted-test')))

def test_hosted_qualification_uses_the_file_consumer_without_inline_key_overrides(monkeypatch,tmp_path):
    from railway_engine.evaluation.checkpoint.defense import qualify_live
    class Selected(Exception): pass
    for name in ('RAIL_HOSTED_API_KEY','OPENAI_KEY','OPENAI_API_KEY'):
        monkeypatch.setenv(name,'synthetic-must-not-forward')
    monkeypatch.setenv('RAIL_HOSTED_ENV_FILE','/opaque/owner-key.env')
    def resolve(environ=None,*,profile_name=None,**kwargs):
        assert profile_name=='hosted'
        assert environ['RAIL_HOSTED_ENV_FILE']=='/opaque/owner-key.env'
        assert not any(k in environ for k in ('RAIL_HOSTED_API_KEY','OPENAI_KEY','OPENAI_API_KEY'))
        raise Selected()
    monkeypatch.setattr('railway_engine.models.composition.resolve_profile',resolve)
    with pytest.raises(Selected):
        qualify_live(tmp_path/'qualification.json',profile='hosted',store=None,source_id='synthetic',
            budget=100,run_budget=10,scope='synthetic')
