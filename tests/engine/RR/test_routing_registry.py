from copy import deepcopy
import json

import pytest

from railway_engine.skills.registry import load_registry
from tests.engine.RR.test_skill_registry import registry_tree


@pytest.mark.parametrize('field,unknown',[('evidence','private-corpus'),('model','auto-tools')])
def test_unknown_structural_requirements_fail_registry_loading(registry_tree,field,unknown):
    path=registry_tree/'config/skills/capabilities/skill.yaml'
    value=json.loads(path.read_text())
    value['requires'][field]=[unknown]
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='requirement'):
        load_registry(registry_tree,check_versions=False)


def test_legacy_trigger_is_not_registry_routing_authority(registry_tree):
    path=registry_tree/'config/skills/capabilities/skill.yaml'
    value=json.loads(path.read_text())
    value['trigger']['rule']='retired-metadata'
    path.write_text(json.dumps(value))
    assert load_registry(registry_tree,check_versions=False).skills['capabilities'].id=='capabilities'
