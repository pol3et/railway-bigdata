"""Typed rule facts and local, version-pinned rule packs fail closed."""
from dataclasses import replace
import json
from pathlib import Path
import runpy
import shutil

import pytest


ROOT = Path(__file__).resolve().parents[3]


def test_unknown_catalogue_id_has_a_repair_and_precise_path():
    from railway_engine.rules import FieldIssue, RuleContext, evaluate

    violations = evaluate(RuleContext(invalid_ids=(FieldIssue('/geos/0/id', 'XX is not held'),)))
    assert [(v.rule, v.path, v.severity) for v in violations] == [('P-ID-1', '/geos/0/id', 'block')]
    assert violations[0].detail == 'XX is not held'
    assert [r.generator for r in violations[0].repairs] == ['choose_catalogue_id']
    assert not any(r.safe for r in violations[0].repairs)


def test_valid_typed_facts_pass_every_plan_rule():
    from railway_engine.rules import PeriodCoverage, RuleContext, evaluate

    assert evaluate(RuleContext(geos=('AT', 'HU'), step_count=2, cell_count=12,
                               periods=(PeriodCoverage('/period', ('2010', '2011'), ('2010', '2011')),))) == []


def test_invalid_origin_is_rejected_without_question_text():
    from railway_engine.rules import FieldIssue, RuleContext, evaluate

    violations = evaluate(RuleContext(invalid_origins=(FieldIssue('/geos/0/from', 'Unverified origin'),)))
    assert [(v.rule, v.path) for v in violations] == [('P-ENT-1', '/geos/0/from')]
    assert [r.generator for r in violations[0].repairs] == ['cite_or_drop_entity']
    with pytest.raises(TypeError):
        RuleContext(question='Australia')
    with pytest.raises(TypeError, match='RuleContext'):
        evaluate({'question': 'Australia'})


def test_known_not_held_collision_preserves_the_two_territories():
    from railway_engine.rules import EntityCollision, RuleContext, evaluate

    violations = evaluate(RuleContext(collisions=(EntityCollision('/geos/0', 'AT', 'AU', 'Australia'),)))
    assert [(v.rule, v.severity) for v in violations] == [('P-ENT-2', 'block')]
    assert violations[0].facts == {'chosen_id': 'AT', 'not_held_id': 'AU', 'label': 'Australia'}
    assert [r.generator for r in violations[0].repairs] == ['drop_not_held', 'ask_entity']


def test_period_rule_uses_actual_held_labels_including_interior_gaps():
    from railway_engine.rules import PeriodCoverage, RuleContext, evaluate

    violations = evaluate(RuleContext(periods=(PeriodCoverage('/period', ('2010', '2011', '2012'), ('2010', '2012')),)))
    assert [(v.rule, v.path) for v in violations] == [('P-PER-1', '/period')]
    assert violations[0].facts['missing'] == ['2011']
    assert violations[0].facts['held'] == ['2010', '2012']
    assert [(r.generator, r.safe) for r in violations[0].repairs] == [('clamp_period', True)]


def test_missing_values_warn_with_a_gap_reason_instead_of_rejecting_partial_data():
    from railway_engine.rules import MissingCell, RuleContext, evaluate

    violations = evaluate(RuleContext(missing_cells=(MissingCell('/cells/HU/2015', 'HU', '2015', 'not_published'),)))
    assert [(v.rule, v.severity) for v in violations] == [('P-MISS-1', 'warn')]
    assert violations[0].facts == {'geo': 'HU', 'period': '2015', 'reason': 'not_published'}
    assert {r.generator for r in violations[0].repairs} == {'common_period', 'drop_missing_geos'}
    assert violations[0].caveat


@pytest.mark.parametrize(('changes', 'path', 'actual', 'limit'), [
    ({'geos': tuple(f'G{i}' for i in range(41))}, '/geos', 41, 40),
    ({'step_count': 7}, '/steps', 7, 6),
    ({'cell_count': 10001}, '/cells', 10001, 10000),
])
def test_size_rule_blocks_each_budget_independently(changes, path, actual, limit):
    from railway_engine.rules import RuleContext, evaluate

    violations = evaluate(RuleContext(**changes))
    assert [(v.rule, v.path, v.facts['actual'], v.facts['limit']) for v in violations] == [
        ('P-SIZE-1', path, actual, limit)]
    assert evaluate(RuleContext(geos=tuple(f'G{i}' for i in range(40)), step_count=6, cell_count=10000)) == []


def test_aggregate_is_a_violation_only_inside_country_comparisons():
    from railway_engine.rules import RuleContext, evaluate

    context = RuleContext(geos=('AT', 'HU', 'EU27_2020'), aggregate_geos=('EU27_2020',))
    assert evaluate(context) == []
    violation, = evaluate(replace(context, compares_countries=True))
    assert (violation.rule, violation.path) == ('P-GEO-2', '/geos')
    assert violation.facts['aggregates'] == ['EU27_2020']
    assert [(r.generator, r.safe) for r in violation.repairs] == [('move_aggregates_to_reference', True)]
    assert evaluate(replace(context, geos=('AT', 'HU'), compares_countries=True)) == []


def test_evaluation_filters_stages_and_serializes_repair_requests():
    from railway_engine.rules import FieldIssue, RuleContext, evaluate

    context = RuleContext(invalid_ids=(FieldIssue('/measures/0', 'Not held'),))
    assert evaluate(replace(context, stage='result')) == []
    value = evaluate(context)[0].to_dict()
    assert value['rule'] == 'P-ID-1'
    assert value['message'] and value['user_sentence']
    assert value['repairs'] == [{'generator': 'choose_catalogue_id', 'safe': False}]
    json.dumps(value)


@pytest.fixture
def rule_tree(tmp_path):
    shutil.copytree(ROOT / 'config/rules', tmp_path / 'config/rules')
    target = tmp_path / 'contracts/schema/rule.schema.json'
    target.parent.mkdir(parents=True)
    for schema in (ROOT / 'contracts/schema').glob('rule*.schema.json'):
        shutil.copyfile(schema, target.parent / schema.name)
    return tmp_path


def test_registry_rejects_unknown_checks_repairs_and_parameters(rule_tree):
    from jsonschema import ValidationError
    from railway_engine.rules import load_registry

    path = rule_tree / 'config/rules/plan.yaml'
    original = json.loads(path.read_text())
    for field, value in [('check', 'arbitrary.import'), ('repairs', ['arbitrary.patch']), ('params', {'question_regex': '.*'})]:
        changed = json.loads(json.dumps(original))
        changed['rules'][0][field] = value
        path.write_text(json.dumps(changed))
        with pytest.raises((ValueError, ValidationError)):
            load_registry(rule_tree, check_versions=False)


def test_registry_rejects_duplicate_rules_and_mismatched_pack_id(rule_tree):
    from railway_engine.rules import load_registry

    path = rule_tree / 'config/rules/plan.yaml'
    original = json.loads(path.read_text())
    changed = json.loads(json.dumps(original))
    changed['rules'].append(changed['rules'][0])
    path.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match='[Dd]uplicate'):
        load_registry(rule_tree, check_versions=False)
    original['id'] = 'wrong-file'
    path.write_text(json.dumps(original))
    with pytest.raises(ValueError, match='mismatch'):
        load_registry(rule_tree, check_versions=False)


def test_registry_rejects_unpinned_edits_and_missing_packs(rule_tree):
    from railway_engine.rules import load_registry

    path = rule_tree / 'config/rules/plan.yaml'
    original = load_registry(rule_tree)
    manifest = json.loads(path.read_text())
    manifest['rules'][0]['model_message'] += ' Changed.'
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='digest'):
        load_registry(rule_tree)
    assert original.digest != load_registry(rule_tree, check_versions=False).digest
    path.unlink()
    with pytest.raises(ValueError, match='[Mm]issing|[Ee]mpty'):
        load_registry(rule_tree)


def test_schema_changes_invalidate_the_pack_version(rule_tree):
    from railway_engine.rules import load_registry

    path = rule_tree / 'contracts/schema/rule.schema.json'
    schema = json.loads(path.read_text())
    schema['description'] = 'Changed contract'
    path.write_text(json.dumps(schema))
    with pytest.raises(ValueError, match='digest'):
        load_registry(rule_tree)


def test_rule_parameters_are_data_driven_but_bounded(rule_tree):
    from railway_engine.rules import RuleContext, evaluate, load_registry

    path = rule_tree / 'config/rules/plan.yaml'
    manifest = json.loads(path.read_text())
    size = next(rule for rule in manifest['rules'] if rule['id'] == 'P-SIZE-1')
    size['params']['max_cells'] = 2
    path.write_text(json.dumps(manifest))
    registry = load_registry(rule_tree, check_versions=False)
    assert evaluate(RuleContext(cell_count=2), registry=registry) == []
    violation, = evaluate(RuleContext(cell_count=3), registry=registry)
    assert violation.facts['limit'] == 2
    size['params']['max_geos'] = 41
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError):
        load_registry(rule_tree, check_versions=False)


def test_safe_auto_fix_cannot_be_assigned_to_an_unsafe_generator(rule_tree):
    from railway_engine.rules import load_registry

    path = rule_tree / 'config/rules/plan.yaml'
    manifest = json.loads(path.read_text())
    manifest['rules'][0]['auto_fix'] = 'choose_catalogue_id'
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='safe'):
        load_registry(rule_tree, check_versions=False)


def test_registry_rejects_symlinked_rule_packs(rule_tree, tmp_path):
    from railway_engine.rules import load_registry

    path = rule_tree / 'config/rules/plan.yaml'
    moved = tmp_path / 'outside.yaml'
    path.rename(moved)
    path.symlink_to(moved)
    with pytest.raises(ValueError, match='local'):
        load_registry(rule_tree, check_versions=False)


def test_registry_rejects_manifest_fields_outside_the_contract(rule_tree):
    from jsonschema import ValidationError
    from railway_engine.rules import load_registry

    path = rule_tree / 'config/rules/plan.yaml'
    manifest = json.loads(path.read_text())
    manifest['rules'][0]['question'] = 'not a typed fact'
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValidationError):
        load_registry(rule_tree, check_versions=False)


def test_pinning_refuses_to_overwrite_a_published_version(rule_tree):
    pin = runpy.run_path(str(ROOT / 'scripts/pin-rules.py'))['main']
    before = (rule_tree / 'config/rules/versions.json').read_bytes()
    path = rule_tree / 'config/rules/plan.yaml'
    manifest = json.loads(path.read_text())
    manifest['rules'][0]['model_message'] += ' Changed.'
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='Bump'):
        pin(rule_tree)
    assert (rule_tree / 'config/rules/versions.json').read_bytes() == before
    published_version = manifest['version']
    manifest['version'] = '99.0'
    path.write_text(json.dumps(manifest))
    pin(rule_tree)
    after = json.loads((rule_tree / 'config/rules/versions.json').read_text())
    assert after['plan'][published_version] == json.loads(before)['plan'][published_version]
    assert after['plan']['99.0'] != after['plan'][published_version]
