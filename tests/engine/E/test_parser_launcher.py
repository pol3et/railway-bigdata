"""Windows launcher needs no PowerShell script policy changes."""

import importlib.util
from pathlib import Path


def launcher():
    path = Path(__file__).resolve().parents[3] / "scripts/launch_parser_checks.py"
    spec = importlib.util.spec_from_file_location("parser_launcher", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_docker_denial_is_saved_and_no_services_start(tmp_path):
    module = launcher()
    calls = []

    def denied(command, log):
        calls.append(command)
        log.write("Synthetic Docker permission denied\n")
        return 1

    assert module.launch(tmp_path, invoke=denied) == 1
    assert len(calls) == 1 and calls[0][1] == "version"
    log = tmp_path / "output/evidence/parser-checks/light/launcher.txt"
    assert "permission denied" in log.read_text()
    assert "checks have not started" in log.read_text()


def test_launcher_preserves_mount_paths_and_stops_only_its_test_database(tmp_path):
    module = launcher()
    cache = tmp_path / "model cache with spaces"
    cache.mkdir()
    (cache / "offline-assets.json").write_text("{}")
    calls = []

    def success(command, log):
        calls.append(command)
        return 0

    assert module.launch(tmp_path, model_cache=cache, full=True, invoke=success) == 0
    run = next(command for command in calls if "run" in command)
    assert f"{cache.resolve()}:/models:ro" in run
    assert "RAIL_MODEL_CACHE_ROOT=/models" in run
    assert all("rail-parser-tests" in command for command in calls[1:])
    assert calls[-1][-2:] == ["stop", "db"]
    assert not any("down" in command for command in calls)
