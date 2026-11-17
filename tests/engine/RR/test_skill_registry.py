"""Manifest authority is bounded, and the E1 model inputs match pre-migration code."""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import shutil

import pytest

from railway_engine.skills.registry import ROOT, load_registry
from railway_engine.skills.run import SkillRun
from railway_engine.skills.selection import Selection


@pytest.fixture
def registry_tree(tmp_path):
    for name in ('config/skills', 'contracts/tools', 'contracts/schema', 'config/rules'):
        shutil.copytree(ROOT / name, tmp_path / name)
    for name in ('config/roles.yaml', 'config/evaluation/defense.json'):
        (tmp_path/name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT/name, tmp_path/name)
    return tmp_path


def test_manifest_inputs_equal_pre_migration_code_constants():
    from railway_engine.runtime.loop.service import TOOL_NAMES, TOOL_DESCRIPTIONS
    from railway_engine.runtime.loop.edit import EDIT_TOOLS, ACTIVE_MS
    from railway_engine.runtime.loop.document import TOOLS
    baseline = json.loads((ROOT/'tests/fixtures/skills/inputs.json').read_text())
    registry = load_registry()
    prompts = {'stats-compare':'analyst.md', 'stats-lookup':'analyst.md', 'widget-edit':'widget-edit.md',
               'document-question':'document.md', 'project-finding':'project.md'}
    # Every pre-migration bundle must still exist and remain active. New v2
    # host capabilities have their own boundary tests, not a fabricated E1 baseline.
    assert {ident for ident, skill in registry.active.items() if skill.manifest['schema_version']=='skill/1'} == set(baseline['tools']) | {'explain-change'}
    for ident in baseline['tools']:
        skill = registry.active[ident]
        if ident == 'explain-change': continue  # E2 replaces only the former refusal.
        assert skill.manifest['tools'] == baseline['tools'][ident]
        assert skill.manifest['limits'] == baseline['limits'][ident]
        if ident in prompts:
            assert skill.instructions.encode() == baseline['prompts'][prompts[ident]].encode()
    assert tuple(registry.skills['stats-compare'].manifest['tools']['allowed']) == TOOL_NAMES
    assert registry.skills['stats-compare'].manifest['tools']['notes'] == TOOL_DESCRIPTIONS
    assert tuple(registry.skills['stats-lookup'].manifest['tools']['allowed']) == TOOL_NAMES
    assert tuple(registry.skills['widget-edit'].manifest['tools']['allowed']) == EDIT_TOOLS
    assert registry.skills['widget-edit'].manifest['limits']['active_ms'] == ACTIVE_MS
    assert tuple(registry.skills['document-question'].manifest['tools']['allowed']) == TOOLS


@pytest.mark.parametrize('damage', ['tool', 'budget', 'role_cap', 'handler', 'rule', 'id', 'escape', 'draft_activation', 'version'])
def test_registry_rejects_widening_unknowns_and_unversioned_edits(registry_tree, damage):
    path = registry_tree/'config/skills'/('explain-change' if damage == 'draft_activation' else 'stats-compare')/'skill.yaml'
    manifest = json.loads(path.read_text())
    if damage == 'tool': manifest['tools']['allowed'].append('step_append')
    if damage == 'budget': manifest['limits']['model_calls'] = 21
    if damage == 'role_cap': manifest['limits']['output_tokens'] = 2049
    if damage == 'handler': manifest['handler']['binder'] = 'arbitrary.import'
    if damage == 'rule': manifest['trigger']['rule'] = 'not_registered'
    if damage == 'id': manifest['id'] = 'wrong-folder'
    if damage == 'escape': manifest['instructions'] = '../../roles.yaml'
    if damage == 'draft_activation': manifest['handler']['binder'] = 'explanation.not_implemented'
    if damage == 'version': manifest['card']['description'] = 'Changed without a version bump'
    path.write_text(json.dumps(manifest))
    from jsonschema import ValidationError
    with pytest.raises((ValueError, ValidationError)):
        load_registry(registry_tree)


def test_draft_cannot_construct_executable_run():
    from dataclasses import replace
    registry = load_registry()
    active = registry.skills['explain-change']
    draft = replace(active, manifest=dict(active.manifest, status='draft'))
    selection = Selection(draft, registry.digest, 'explanation', 'rule', 'explanation.change')
    with pytest.raises(ValueError, match='Only active'):
        SkillRun(selection)


def test_contract_dependency_changes_skill_digest(registry_tree):
    before = load_registry(registry_tree)
    path = registry_tree/'contracts/schema/answer.schema.json'
    value = json.loads(path.read_text()); value['description'] = 'Changed dependency'
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='digest'):
        load_registry(registry_tree)
    after = load_registry(registry_tree, check_versions=False)
    assert before.digest != after.digest


def test_model_definitions_keep_edit_strict_schema_and_prefix():
    from railway_engine.runtime.loop.edit import edit_definitions
    registry = load_registry()
    run = SkillRun(Selection(registry.skills['widget-edit'], registry.digest, 'edit', 'rule', 'widget.edit'))
    assert edit_definitions(skill_run=run) == edit_definitions()


@pytest.mark.parametrize('damage',['preset','writes','first'])
def test_e1_rejects_unimplemented_authority_settings(registry_tree,damage):
    path=registry_tree/'config/skills/stats-compare/skill.yaml'
    manifest=json.loads(path.read_text())
    if damage=='preset': manifest['widgets']['presets']=[]
    if damage=='writes': manifest['safety']['writes']='none'
    if damage=='first': manifest['tools']['first']='record_get'
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError,match='E1'):
        load_registry(registry_tree,check_versions=False)


@pytest.mark.parametrize('missing',['manifest','folder'])
def test_registry_fails_closed_when_a_pinned_bundle_disappears(registry_tree,missing):
    folder=registry_tree/'config/skills/document-question'
    if missing=='manifest': (folder/'skill.yaml').unlink()
    else: shutil.rmtree(folder)
    with pytest.raises(ValueError,match='[Mm]issing'):
        load_registry(registry_tree)
