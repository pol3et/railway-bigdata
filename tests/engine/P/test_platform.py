"""Platform boundary checks; synthetic assets/components are test-only stand-ins."""

import hashlib
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[3]


def platform():
    path = ROOT / "infra/containers/platform.py"
    assert path.is_file(), "platform operations have not been implemented"
    spec = importlib.util.spec_from_file_location("rail_platform", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_script(name, *args, env=None):
    script = ROOT / "scripts" / name
    assert script.is_file(), f"scripts/{name} has not been implemented"
    return subprocess.run(
        [str(script), *args], cwd=ROOT, env=env,
        capture_output=True, text=True, timeout=30,
    )


def compose():
    path = ROOT / "compose.yaml"
    assert path.is_file(), "new default stack is missing"
    return yaml.safe_load(path.read_text())


def test_missing_external_drive_stops_start(tmp_path):
    env = {**os.environ, "RAIL_EXTERNAL_DRIVE_MARKER": str(tmp_path / "missing/README.md"),
           "RAIL_RAW_ROOT": str(tmp_path / "raw")}
    result = run_script("dev", env=env)
    assert result.returncode != 0
    assert "external drive" in result.stderr.lower()
    assert "starting" not in result.stdout.lower()


def test_raw_root_cannot_escape_drive(tmp_path):
    drive = tmp_path / "drive"
    drive.mkdir()
    marker = drive / "README.md"
    marker.touch()
    outside = tmp_path / "outside"
    outside.mkdir()
    (drive / "raw").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError, match="external drive"):
        platform().external_paths({"RAIL_EXTERNAL_DRIVE_MARKER": str(marker),
                                   "RAIL_RAW_ROOT": str(drive / "raw")})


def test_only_required_ports_published():
    config = compose()
    published = [(name, port) for name, service in config["services"].items()
                 for port in service.get("ports", [])]
    assert published == [("database", "127.0.0.1:${RAIL_POSTGRES_PORT:-55411}:5432")]
    assert all("container_name" not in s for s in config["services"].values())


def write_assets(root):
    """Tiny stand-ins validate integrity; these are never usable model weights."""
    manifest = {"version": 1, "models": {}}
    for name in ("docling", "bge-m3"):
        target = root / name / "weights.bin"
        target.parent.mkdir(parents=True)
        target.write_bytes(b"synthetic-test-only")
        manifest["models"][name] = {
            "revision": "a" * 40, "license": "MIT",
            "files": {f"{name}/weights.bin": hashlib.sha256(target.read_bytes()).hexdigest()},
        }
    (root / "offline-assets.json").write_text(json.dumps(manifest))


def test_worker_images_have_offline_assets(tmp_path):
    ops = platform()
    with pytest.raises(ValueError, match="offline-assets"):
        ops.verify_assets(tmp_path)
    write_assets(tmp_path)
    assert ops.verify_assets(tmp_path) == ["bge-m3", "docling"]
    (tmp_path / "bge-m3/weights.bin").write_bytes(b"changed")
    with pytest.raises(ValueError, match="hash"):
        ops.verify_assets(tmp_path)
    doc = compose()["services"]["worker-doc"]
    assert doc["build"]["dockerfile"] == "infra/containers/document.Dockerfile"
    assert doc["environment"]["HF_HUB_OFFLINE"] == "1"
    assert doc["environment"]["TRANSFORMERS_OFFLINE"] == "1"


@pytest.mark.parametrize("malicious", ["../outside.bin", "/outside.bin"])
def test_assets_reject_paths_outside_cache(tmp_path, malicious):
    write_assets(tmp_path)
    path = tmp_path / "offline-assets.json"
    data = json.loads(path.read_text())
    data["models"]["docling"]["files"] = {malicious: "0" * 64}
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="path"):
        platform().verify_assets(tmp_path)


def test_assets_reject_unregistered_files(tmp_path):
    write_assets(tmp_path)
    (tmp_path / "unregistered.bin").write_bytes(b"not inventoried")
    with pytest.raises(ValueError, match="unregistered"):
        platform().verify_assets(tmp_path)


def test_scoped_check_dispatch():
    ops = platform()
    assert ops.check_commands("P", ROOT) == [[sys.executable, "-m", "pytest", "tests/engine/P"]]
    assert ops.check_commands("DA", ROOT)[0][-1] == "tests/engine/DA"
    with pytest.raises(ValueError, match="lane"):
        ops.check_commands("../", ROOT)
    result = run_script("check", "--help")
    assert result.returncode == 0
    assert "lane" in result.stdout.lower()


def test_default_stack_uses_engine():
    config = compose()
    services = config["services"]
    assert {"database", "migrate", "extension-probe", "api", "web", "rail-evidence",
            "rail-workspace", "worker-net", "worker-cpu", "worker-doc", "worker-embed",
            "worker-model", "worker-matcher", "worker-judge", "worker-triage",
            "worker-prelabel", "reaper", "admin"} <= set(services)
    assert "minio" not in services and "scheduler" not in services
    assert "railway_engine" in (ROOT / "Dockerfile").read_text()
    assert not (ROOT / "docker-compose.yml").exists()
    for name in ("api", "rail-evidence", "rail-workspace", "worker-net", "reaper", "admin"):
        assert services[name]["depends_on"]["migrate"]["condition"] == "service_completed_successfully"
        assert "healthcheck" in services[name]
        assert services[name]["mem_limit"]
    assert services["worker-model"]["command"] != services["worker-prelabel"]["command"]


def test_retired_dashboard_not_linked():
    for relative in ("AGENTS.md", "README.md", "docs/TASKS.md"):
        text = (ROOT / relative).read_text()
        assert "https://pol3et.github.io/railway-bigdata/" not in text
        assert "docs/index.html" not in text
        assert "dashboard-sync-reminder" not in text
    tracked_html = subprocess.check_output(["git", "show", "HEAD:docs/index.html"], cwd=ROOT)
    html = ROOT / "docs/index.html"
    if html.exists():
        assert html.read_bytes() == tracked_html
    assert not (ROOT / ".github/workflows/dashboard-sync-reminder.yml").exists()


def test_manifest_order_not_directory_order(tmp_path):
    migrations = tmp_path / "db/migrations"
    migrations.mkdir(parents=True)
    for name in ("0001_a.sql", "0002_b.sql", "unlisted.sql"):
        (migrations / name).write_text("SELECT 1;")
    manifest = tmp_path / "contracts/migrations.json"
    manifest.parent.mkdir()
    manifest.write_text(json.dumps({"migrations": [
        {"file": "0002_b.sql", "owner": "DA"}, {"file": "0001_a.sql", "owner": "DA"}]}))
    assert [p.name for p in platform().migration_files(tmp_path)] == ["0002_b.sql", "0001_a.sql"]


def test_manifest_missing_file_fails_before_database(tmp_path):
    manifest = tmp_path / "contracts/migrations.json"
    manifest.parent.mkdir()
    manifest.write_text('{"migrations":[{"file":"missing.sql","owner":"DA"}]}')
    with pytest.raises(ValueError, match="migration"):
        platform().migration_files(tmp_path)


def test_cli_reports_missing_component_without_claiming_health(capsys):
    from railway_engine.cli import main
    assert main(["component", "jobs", "worker", "--lane", "net"]) == 78
    assert "unavailable" in capsys.readouterr().err


def test_cli_loads_component_without_central_registration(tmp_path, monkeypatch, capsys):
    import railway_engine
    from railway_engine.cli import main
    component = tmp_path / "fixture_component"
    component.mkdir()
    (component / "__init__.py").touch()
    (component / "cli.py").write_text(
        'def main(args):\n    print("fixture:" + ",".join(args))\n    return 0\n')
    monkeypatch.setattr(railway_engine, "__path__", [*railway_engine.__path__, str(tmp_path)])
    assert main(["component", "fixture_component", "one", "two"]) == 0
    assert capsys.readouterr().out == "fixture:one,two\n"
