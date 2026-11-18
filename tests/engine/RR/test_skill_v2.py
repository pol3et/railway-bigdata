"""Versioned bundles pin executable authority while draft stays unrunnable."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import shutil

import pytest
from jsonschema import ValidationError

from railway_engine.skills.registry import ROOT, load_registry
from railway_engine.skills.run import SkillRun
from railway_engine.skills.selection import Selection
from railway_engine.ask.wire import SUPPORTED_OPERATIONS


@pytest.fixture
def tree(tmp_path):
    for name in ('config/skills', 'contracts/tools', 'contracts/schema', 'contracts/jobs', 'config/rules'):
        shutil.copytree(ROOT / name, tmp_path / name)
    for name in ('config/roles.yaml', 'config/evaluation/defense.json'):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, tmp_path / name)
    return tmp_path


def test_active_statistics_exposes_pinned_policy_and_phase_roles():
    registry = load_registry()
    assert 'statistics' in registry.skills
    skill = registry.skills['statistics']
    assert skill.manifest['schema_version'] == 'skill/2'
    assert registry.active['statistics'] is skill
    assert skill.operations == SUPPORTED_OPERATIONS
    assert skill.rules == ('plan',)
    assert skill.pins_sha256 == skill.digest
    assert skill.manifest['limits'] == dict(role='analyst', model_calls=6, tool_calls=8, output_tokens=2048, deadline_s=45)
    assert skill.manifest['phase_roles'] == dict(route='router', plan='analyst', repair='repair', final='final')
    assert not {'trigger', 'input'} & set(skill.manifest)
    assert 'binder' not in skill.manifest['handler']
    run = SkillRun(Selection(skill, registry.digest, 'statistics', 'direct', 'test'))
    assert run.binder is None
    assert run.phase_role('plan') == 'analyst'


def test_disabled_bundle_does_not_import_removed_handlers(tree):
    path = tree / 'config/skills/stats-compare/skill.yaml'
    manifest = json.loads(path.read_text())
    manifest.update(status='disabled')
    manifest['handler']['binder'] = 'deleted.statistics.bind'
    manifest['handler']['validator'] = 'deleted.statistics.validate'
    manifest['handler']['done_checks'] = ['deleted.statistics.check']
    path.write_text(json.dumps(manifest))
    registry = load_registry(tree, check_versions=False)
    assert 'stats-compare' not in registry.active
    path.with_name('instructions.md').unlink()
    with pytest.raises(ValueError, match='local regular file'):
        load_registry(tree, check_versions=False)


@pytest.mark.parametrize('damage', ['recipe', 'rule', 'phase'])
def test_v2_content_dependencies_change_pin(tree, damage):
    assert (tree / 'config/skills/statistics/skill.yaml').is_file()
    before = load_registry(tree)
    if damage == 'recipe':
        path = tree / 'config/skills/statistics/recipes/compare.ask.json'
        value = json.loads(path.read_text()); value['not_applied'] = [{'text': 'draft', 'why': 'not_understood'}]
    elif damage == 'rule':
        path = tree / 'config/rules/plan.yaml'
        value = json.loads(path.read_text()); value['description'] = 'changed rules'
    else:
        path = tree / 'config/roles.yaml'
        value = json.loads(path.read_text()); value['roles']['repair']['calls_per_day'] += 1
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='digest'):
        load_registry(tree)
    after = load_registry(tree, check_versions=False)
    assert before.skills['statistics'].digest != after.skills['statistics'].digest
    assert before.skills['stats-compare'].digest == after.skills['stats-compare'].digest


@pytest.mark.parametrize('damage', ['binder', 'trigger', 'input', 'unknown_role', 'unknown_operation', 'missing_recipe', 'escaped_recipe'])
def test_v2_rejects_invalid_authority_or_assets(tree, damage):
    path = tree / 'config/skills/statistics/skill.yaml'
    assert path.is_file()
    manifest = json.loads(path.read_text())
    if damage == 'binder': manifest['handler']['binder'] = 'statistics.bind'
    if damage == 'trigger': manifest['trigger'] = {'rule': None, 'priority': 1}
    if damage == 'input': manifest['input'] = {'slots': []}
    if damage == 'unknown_role': manifest['phase_roles']['repair'] = 'unknown'
    if damage == 'unknown_operation': manifest['operations'].append('aggregate')
    if damage == 'missing_recipe': manifest['recipes'][0] = 'recipes/absent.yaml'
    if damage == 'escaped_recipe': manifest['recipes'][0] = '../../../roles.yaml'
    path.write_text(json.dumps(manifest))
    with pytest.raises((ValueError, ValidationError)):
        load_registry(tree, check_versions=False)


def test_v2_activated_bundle_has_no_e1_binder_requirement(tree):
    path = tree / 'config/skills/statistics/skill.yaml'
    assert path.is_file()
    manifest = json.loads(path.read_text()); manifest['status'] = 'active'
    path.write_text(json.dumps(manifest))
    registry = load_registry(tree, check_versions=False)
    run = SkillRun(Selection(registry.active['statistics'], registry.digest, 'statistics', 'direct', 'test'))
    assert run.phase_role('plan') == 'analyst'
    assert run.phase_role('repair') == 'repair'
    assert run.binder is None
    # Summary is final-phase only; the planning phase cannot narrate values.
    assert {t['name'] for t in run.definitions()} == set(run.tools) - {'wrong_skill','summary_draft'}
    assert set(run.checks)=={'ask.requested'}
    with pytest.raises(ValueError): run.phase_role('unknown')
