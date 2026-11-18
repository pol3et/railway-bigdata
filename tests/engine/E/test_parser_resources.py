"""Lightweight checks must avoid local models and retain explicit resource limits."""

import importlib.util
from pathlib import Path

import yaml
import pytest

ROOT = Path(__file__).resolve().parents[3]


def test_parser_checkout_preserves_published_skill_contract_pins():
    # Loading an ordinary conversation must still validate every published skill.
    # This catches byte changes to existing transitive tool contracts before DB checks.
    from railway_engine.skills.registry import load_registry

    assert load_registry().active


def script(name):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / (name + ".py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_default_ignores_available_model_cache(tmp_path):
    root = tmp_path / "engine"
    root.mkdir()
    cache = tmp_path / "parser-model-assets"
    cache.mkdir()
    (cache / "offline-assets.json").write_text("{}")
    calls = []
    assert script("launch_parser_checks").launch(root, invoke=lambda command, log: calls.append(command) or 0) == 0
    run = next(command for command in calls if "run" in command)
    assert not any(":/models" in value for value in run)
    assert "--full" not in run


def test_full_explicitly_mounts_cache_and_uses_larger_budget(tmp_path):
    cache = tmp_path / "models with spaces"
    cache.mkdir()
    (cache / "offline-assets.json").write_text("{}")
    calls = []
    assert script("launch_parser_checks").launch(
        tmp_path, full=True, model_cache=cache,
        invoke=lambda command, log: calls.append(command) or 0,
    ) == 0
    run = next(command for command in calls if "run" in command)
    assert f"{cache.resolve()}:/models:ro" in run
    assert "--full" in run
    assert any(value.endswith("compose.parser-full-tests.yaml") for value in run)


def test_light_and_full_test_plans_are_distinct():
    module = script("parser_checks")
    light = module.check_commands(full=False)
    full = module.check_commands(full=True)
    assert light["F"][-2:] == ["-m", "not local_model"]
    assert "-m" not in full["F"]
    assert all(light[scope] == full[scope] for scope in ("E", "N", "R", "contracts"))


def test_statistics_scope_runs_the_canonical_unit_and_database_plan(tmp_path):
    calls = []
    assert script("launch_parser_checks").launch(
        tmp_path, scopes=["A"], invoke=lambda command, log: calls.append(command) or 0,
    ) == 0
    run = next(command for command in calls if "run" in command)
    assert run[-2:] == ["--scope", "A"]
    assert not any(":/models" in value for value in run)
    plan = script("parser_checks").check_commands()
    assert plan["A"][1:] == ["infra/containers/platform_ops.py", "check", "A", "-q"]


def test_invalid_scope_starts_nothing(tmp_path):
    calls = []
    assert script("launch_parser_checks").launch(
        tmp_path, scopes=["invalid"], invoke=lambda command, log: calls.append(command) or 0,
    ) == 1
    assert calls == []


@pytest.mark.parametrize("scope",["J","JS","Q","D","TF","K"])
def test_related_acceptance_scope_can_run_alone_without_model_weights(scope,tmp_path):
    calls=[]
    assert script("launch_parser_checks").launch(
        tmp_path,scopes=[scope],invoke=lambda command,log:calls.append(command) or 0)==0
    run=next(command for command in calls if "run" in command)
    assert run[-2:]==["--scope",scope]
    assert not any(":/models" in value for value in run)
    assert script("parser_checks").check_commands()[scope][2:]==["check",scope,"-q"]


def test_reused_environment_is_pinned_and_preserves_small_resource_profile(tmp_path):
    import json
    calls=[]
    image="sha256:"+"a"*64
    assert script("launch_parser_checks").launch(tmp_path,scopes=["E"],reuse_environment=True,
        read_image=lambda name:image,invoke=lambda command,log:calls.append(command) or 0)==0
    assert ["docker","tag",image,"rail-parser-test-base:sha256-"+"a"*64] in calls
    override=json.loads((tmp_path/"output/evidence/parser-checks/light/reuse-build.json").read_text())
    assert override["services"]["parser"]["build"]["args"]["PARSER_BASE_IMAGE"].endswith("a"*64)
    assert not any(value.endswith("compose.parser-full-tests.yaml") for call in calls for value in call)


def test_missing_reusable_image_never_starts_a_new_dependency_build(tmp_path):
    calls=[]
    assert script("launch_parser_checks").launch(tmp_path,scopes=["E"],reuse_environment=True,
        read_image=lambda name:None,invoke=lambda command,log:calls.append(command) or 0)==1
    assert not any("build" in call or "up" in call for call in calls)


def test_explicit_ocr_uses_local_pinned_engine_without_daemon_mount(tmp_path):
    import json
    calls=[]
    image="sha256:"+"a"*64
    assert script("launch_parser_checks").launch(tmp_path,scopes=["Q"],reuse_environment=True,with_ocr=True,
        read_image=lambda name:image,invoke=lambda command,log:calls.append(command) or 0)==0
    override=json.loads((tmp_path/"output/evidence/parser-checks/light/ocr-build.json").read_text())
    assert override["services"]["parser"]["build"]["args"]=={"PARSER_TEST_OCR":"1"}
    assert override["services"]["parser"]["environment"]=={"RAIL_TEST_OCR_LOCAL":"1"}
    assert not any("docker.sock" in value or ":/models" in value for call in calls for value in call)


def test_locked_environment_refresh_is_explicit_and_keeps_small_runtime_limits(tmp_path):
    import json
    calls=[]
    image="sha256:"+"a"*64
    assert script("launch_parser_checks").launch(tmp_path,scopes=["E"],reuse_environment=True,
        refresh_locked_environment=True,read_image=lambda name:image,
        invoke=lambda command,log:calls.append(command) or 0)==0
    config=json.loads((tmp_path/"output/evidence/parser-checks/light/sync-build.json").read_text())
    assert config["services"]["parser"]["build"]["args"]=={"PARSER_SYNC_OFFLINE":"0"}
    assert not any(value.endswith("compose.parser-full-tests.yaml") for call in calls for value in call)


def test_normal_resources_are_capped():
    config = yaml.safe_load((ROOT / "infra/containers/compose.parser-tests.yaml").read_text())
    assert config["services"]["parser"]["mem_limit"] == "2g"
    assert config["services"]["db"]["mem_limit"] == "512m"
    assert config["services"]["parser"]["cpus"] <= 2
    assert config["services"]["parser"]["environment"]["OMP_NUM_THREADS"] == "1"


def test_peak_metrics_are_optional_and_labelled_in_mebibytes(tmp_path):
    module = script("parser_checks")
    assert module.cgroup_mib("memory.peak", root=tmp_path) is None
    (tmp_path / "memory.peak").write_text(str(10 * 1024 * 1024))
    assert module.cgroup_mib("memory.peak", root=tmp_path) == 10
    (tmp_path / "memory.max").write_text("max")
    assert module.cgroup_mib("memory.max", root=tmp_path) is None
