"""The paid capability is host-only, outside ordinary conversation routing."""
import pytest
from copy import deepcopy
import json
from jsonschema import Draft202012Validator, ValidationError

from railway_engine.skills.registry import load_registry
from railway_engine.skills.registry import ROOT
from railway_engine.skills.run import SkillRun
from railway_engine.skills.selection import Selection


def test_host_skill_is_pinned_and_never_exposes_a_model_tool():
    registry = load_registry()
    skill = registry.skills['web-search']
    manifest = skill.manifest
    assert manifest['schema_version'] == 'skill/2'
    assert manifest['status'] == 'active'
    assert manifest['requires'] == dict(selection='none', evidence=[], network='web', model=[])
    assert manifest['tools']['profile'] == 'web'
    assert manifest['tools']['allowed'] == ['web_search']
    assert manifest['limits'] == dict(role=None, model_calls=0, tool_calls=1, output_tokens=0, deadline_s=20)
    run = SkillRun(Selection(skill, registry.digest, 'web-search', 'direct', 'authorized-action'))
    with pytest.raises(ValueError, match='Host-only'):
        run.definitions()


def test_text_does_not_grant_network_search():
    request = dict(message=dict(text='Search the web for Austria rail freight'), selection=[], answer_to=None)
    from railway_engine.runtime.routing.model import RoutingFacts,eligible_skills
    choices=eligible_skills(load_registry(),RoutingFacts(model=frozenset({'forced_plan','named_tools'})))
    assert choices and all(skill.manifest['requires']['network']=='none' for skill in choices)


@pytest.mark.parametrize('field,patch',[
    ('limits',dict(role='analyst')),
    ('limits',dict(model_calls=1)),
    ('limits',dict(deadline_s=21)),
    ('tools',dict(allowed=['web_search','stats_query'])),
    ('requires',dict(network='none')),
])
def test_host_capability_cannot_widen_into_model_or_evidence_authority(field,patch):
    manifest=deepcopy(load_registry().skills['web-search'].manifest)
    manifest[field].update(patch)
    schema=json.loads((ROOT/'contracts/schema/skill.schema.json').read_text())
    with pytest.raises(ValidationError):Draft202012Validator(schema).validate(manifest)


def test_statistical_schema_does_not_accept_web_operation():
    manifest=deepcopy(load_registry().skills['statistics'].manifest)
    manifest['operations'].append('web_search')
    schema=json.loads((ROOT/'contracts/schema/skill.schema.json').read_text())
    with pytest.raises(ValidationError):Draft202012Validator(schema).validate(manifest)
