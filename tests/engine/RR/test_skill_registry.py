"""Manifest authority stays bounded while versioned edit notes require approval."""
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
    for name in ('config/skills', 'contracts/tools', 'contracts/schema', 'contracts/jobs', 'config/rules'):
        shutil.copytree(ROOT / name, tmp_path / name)
    for name in ('config/roles.yaml', 'config/evaluation/defense.json'):
        (tmp_path/name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT/name, tmp_path/name)
    return tmp_path


def test_manifest_inputs_keep_legacy_pins_and_declare_approval_drafts():
    from railway_engine.runtime.loop.service import TOOL_NAMES, TOOL_DESCRIPTIONS
    from railway_engine.runtime.loop.edit import EDIT_TOOLS
    from railway_engine.runtime.loop.document import TOOLS
    baseline = json.loads((ROOT/'tests/fixtures/skills/inputs.json').read_text())
    registry = load_registry()
    prompts = {'stats-compare':'analyst.md', 'stats-lookup':'analyst.md', 'widget-edit':'widget-edit.md',
               'document-question':'document.md', 'project-finding':'project.md'}
    for ident, skill in registry.active.items():
        if ident in ('explain-change','statistics','web-search','refusal','widget-edit','document-question'): continue  # Separately versioned capabilities.
        assert skill.manifest['tools'] == baseline['tools'][ident]
        assert skill.manifest['limits'] == baseline['limits'][ident]
        if ident in prompts:
            assert skill.instructions.encode() == baseline['prompts'][prompts[ident]].encode()
    assert tuple(registry.skills['stats-compare'].manifest['tools']['allowed']) == TOOL_NAMES
    legacy_notes = registry.skills['stats-compare'].manifest['tools']['notes']
    # Legacy inputs remain pinned; current rendering proposes a saved-work draft.
    assert dict(TOOL_DESCRIPTIONS, render_widget=legacy_notes['render_widget']) == legacy_notes
    assert TOOL_DESCRIPTIONS['render_widget'].startswith('Draft ')
    assert 'requires a person to accept its preview' in TOOL_DESCRIPTIONS['render_widget']
    assert tuple(registry.skills['stats-lookup'].manifest['tools']['allowed']) == TOOL_NAMES
    assert tuple(registry.skills['widget-edit'].manifest['tools']['allowed']) == ('plan_edit', *EDIT_TOOLS)
    # Chart follow-ups use the versioned 30-second active budget.
    assert registry.skills['widget-edit'].manifest['limits']['active_ms'] == 30000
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
    actual, fallback = edit_definitions(skill_run=run), edit_definitions()
    assert [{k: v for k, v in tool.items() if k != 'description'} for tool in actual] == [
        {k: v for k, v in tool.items() if k != 'description'} for tool in fallback]
    notes = run.skill.manifest['tools']['notes']
    for tool, default in zip(actual, fallback):
        assert tool['description'] == notes.get(tool['name'], default['description'])
    for tool in actual:
        if tool['name'] in ('step_rescale', 'step_append', 'widget_annotate'):
            assert tool['description'].startswith('Propose ')
            assert 'APPROVAL_REQUIRED means no change was saved' in tool['description']
            assert 'person must accept the preview' in tool['description']


@pytest.mark.parametrize('damage',['preset','writes','first'])
def test_e1_rejects_unimplemented_authority_settings(registry_tree,damage):
    path=registry_tree/'config/skills/widget-edit/skill.yaml'
    manifest=json.loads(path.read_text())
    if damage=='preset': manifest['widgets']['presets']=['bar']
    if damage=='writes': manifest['safety']['writes']='none'
    if damage=='first': manifest['tools']['first']='route_decision'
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


def test_edit_plan_provider_projection_requires_every_nullable_property():
    from railway_engine.runtime.loop.edit import edit_plan_definitions
    from railway_engine.skills.registry import load_registry
    registry=load_registry()
    run=SkillRun(Selection(registry.skills['widget-edit'],registry.digest,'edit','rule','widget.edit'))
    tools=edit_plan_definitions(run)
    item=tools[0]['parameters']['properties']['operations']['items']
    assert set(item['required'])==set(item['properties'])
    assert {'preset','geos','period_from','period_to'}<=set(item['required'])
    assert tools[0]['strict'] is True
