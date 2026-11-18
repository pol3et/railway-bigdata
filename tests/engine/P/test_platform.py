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
    path = ROOT / "infra/containers/platform_ops.py"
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
    assert published == [("database", "127.0.0.1:${RAIL_POSTGRES_PORT:-55411}:5432"), ("web", "127.0.0.1:${RAIL_WEB_PORT:-3000}:3000")]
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
    assert ops.check_commands("DA", ROOT) == [[sys.executable, "-m", "pytest", "db/tests/DA"]]
    with pytest.raises(ValueError, match="lane"):
        ops.check_commands("../", ROOT)
    result = run_script("check", "--help")
    assert result.returncode == 0
    assert "lane" in result.stdout.lower()


def test_platform_helpers_do_not_shadow_standard_library():
    result = subprocess.run(
        [sys.executable, "-c", "import platform; print(platform.system())"],
        cwd=ROOT / "infra/containers", capture_output=True, text=True, timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() in {"Darwin", "Linux", "Windows"}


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


def test_api_waits_for_tools_and_can_read_integrated_configuration():
    service = compose()["services"]["api"]
    for tool in ("rail-evidence", "rail-workspace"):
        assert service["depends_on"][tool]["condition"] == "service_healthy"
    targets = {v["target"]: v for v in service["volumes"]}
    assert targets["/app/config"]["read_only"] is True
    assert targets["/app/contracts"]["read_only"] is True
    assert "RAIL_COURSE_BASE_URL" in service["environment"]


def test_admin_uses_read_only_browser_and_ad_owned_saved_queries():
    service = compose()["services"]["admin"]
    assert service["image"].startswith("sosedoff/pgweb:")
    assert "@sha256:" in service["image"]
    assert "--readonly" in service["command"]
    assert "--lock-session" in service["command"]
    assert service["environment"]["PGWEB_DATABASE_URL"] == "${RAIL_ADMIN_RO_DATABASE_URL:-}"
    assert service["volumes"] == [{"type": "bind", "source": "./infra/admin", "target": "/queries",
                                    "read_only": True, "bind": {"create_host_path": False}}]


def configure_dev(tmp_path, monkeypatch):
    drive = tmp_path / "drive"
    drive.mkdir()
    (drive / "README.md").touch()
    (drive / "raw").mkdir()
    models = drive / "models"
    models.mkdir()
    write_assets(models)
    monkeypatch.setenv("RAIL_EXTERNAL_DRIVE_MARKER", str(drive / "README.md"))
    monkeypatch.setenv("RAIL_RAW_ROOT", str(drive / "raw"))
    monkeypatch.setenv("RAIL_MODEL_CACHE_ROOT", str(models))
    monkeypatch.setenv("RAIL_OUTPUT_ROOT", str(tmp_path / "output"))
    for key in ("RAIL_POSTGRES_PASSWORD", "RAIL_MIGRATOR_DATABASE_URL", "RAIL_JOB_DATABASE_URL",
                "RAIL_EVIDENCE_DATABASE_URL", "RAIL_WORKSPACE_DATABASE_URL", "RAIL_API_DATABASE_URL",
                "RAIL_ADMIN_RO_DATABASE_URL", "RAIL_JOB_BACKEND", "RAIL_ACQ_WORKER_DATABASE_URL",
                "RAIL_DOC_WORKER_DATABASE_URL", "RAIL_REVIEW_WORKER_DATABASE_URL"):
        monkeypatch.setenv(key, "synthetic-stand-in")
    (tmp_path / "contracts").mkdir()
    (tmp_path / "contracts/migrations.json").write_text('{"migrations":[{"file":"0001.sql"}]}')
    (tmp_path / "db/migrations").mkdir(parents=True)
    (tmp_path / "db/migrations/0001.sql").write_text("SELECT 1;")
    ops = platform()
    monkeypatch.setattr(ops, "ROOT", tmp_path)
    monkeypatch.setattr(ops, "resolve_images", lambda *a: {
        "RAIL_RUNTIME_IMAGE": "fixture-runtime", "RAIL_DOCUMENT_IMAGE": "fixture-document",
        "RAIL_WEB_IMAGE": "fixture-web"})
    return ops


def test_dev_stops_before_migrations_when_database_is_unhealthy(tmp_path, monkeypatch):
    ops = configure_dev(tmp_path, monkeypatch)
    calls = []

    def unhealthy(command, **kwargs):
        calls.append(command)
        raise subprocess.CalledProcessError(1, command)

    monkeypatch.setattr(ops, "run", unhealthy)
    with pytest.raises(subprocess.CalledProcessError):
        ops.full_dev()
    assert len(calls) == 1
    assert calls[0][-1] == "database"


def test_dev_requires_the_job_backend_selected_by_j(tmp_path, monkeypatch):
    ops = configure_dev(tmp_path, monkeypatch)
    monkeypatch.delenv("RAIL_JOB_BACKEND", raising=False)
    monkeypatch.setattr(ops.subprocess, "run", lambda *a, **kw: subprocess.CompletedProcess(
        a[0], 0, stdout='{"vector":"pass"}', stderr=""))
    with pytest.raises(ValueError, match="RAIL_JOB_BACKEND"):
        ops.full_dev()


def test_dev_records_probe_before_starting_application_services(tmp_path, monkeypatch):
    ops = configure_dev(tmp_path, monkeypatch)
    calls = []
    record = {"vector": "pass", "keyword_engine": "builtin", "bm25_probe": "fail"}

    def docker(command, **kwargs):
        calls.append(command)
        prefix = ""
        if command[-1] == "extension-probe" and "--build" in command and "--quiet-build" not in command:
            prefix = "#1 [internal] load local bake definitions\n#1 DONE 0.0s\n"
        return prefix + json.dumps(record)

    monkeypatch.setattr(ops, "run", docker)
    ops.full_dev()
    assert calls[0][-1] == "database"
    assert calls[1][-1] == "extension-probe"
    assert calls[2][-1] == "migrate"
    assert calls[3][-1] == "jobs-setup" and "--wait" not in calls[3]
    assert "api" in calls[4] and "--wait" in calls[4]
    saved = tmp_path / "output/checkpoint/platform/extensions.json"
    assert json.loads(saved.read_text()) == record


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
    assert main(["component", "missing_test_component"]) == 78
    assert "unavailable" in capsys.readouterr().err


def test_sql_helpers_are_owned_by_python_harness(tmp_path):
    folder = tmp_path / "db/tests/DA"
    folder.mkdir(parents=True)
    (folder / "test_foundation.py").touch()
    (folder / "helpers.sql").touch()
    assert platform().check_commands("DA", tmp_path) == [
        [sys.executable, "-m", "pytest", "db/tests/DA"]]


def test_explicit_migration_owners_preserve_manifest_order(tmp_path):
    (tmp_path / "contracts").mkdir()
    (tmp_path / "db/migrations").mkdir(parents=True)
    (tmp_path / "contracts/migrations.json").write_text(json.dumps({"migrations": [
        {"file": "0002_first.sql", "owner": "DA"},
        {"file": "0001_later.sql", "owner": "T"},
        {"file": "0003_last.sql", "owner": "J"}]}))
    for name in ("0002_first.sql", "0003_last.sql"):
        (tmp_path / "db/migrations" / name).write_text("SELECT 1;")
    ops = platform()
    assert [p.name for p in ops.migration_files(tmp_path, owners={"DA", "J"})] == [
        "0002_first.sql", "0003_last.sql"]
    with pytest.raises(ValueError, match="migration"):
        ops.migration_files(tmp_path)
    with pytest.raises(ValueError, match="migration"):
        ops.migration_files(tmp_path, owners={"unknown"})
    with pytest.raises(ValueError, match="migration"):
        ops.migration_files(tmp_path, owners=set())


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


def test_web_lane_runs_its_native_suite_and_typecheck():
    assert platform().check_commands('U', ROOT) == [
        ['npm', '--prefix', 'web', 'test'], ['npm', '--prefix', 'web', 'run', 'typecheck']]


@pytest.mark.parametrize('name', ['storage', 'models', 'labels'])
@pytest.mark.parametrize('prefix', [[], ['component']])
def test_wave_one_component_entry_points(name, prefix):
    result = subprocess.run([sys.executable, '-m', 'railway_engine', *prefix, name, '--help'],
                            cwd=ROOT, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert 'usage:' in result.stdout


def test_page_image_dependencies_in_default_locked_environment():
    from importlib.metadata import version
    assert version('warcio') == '1.8.1'
    assert version('pypdfium2') == '5.15.2'
    assert version('Pillow') == '13.0.0'


def test_documented_statistics_loader_command():
    result = subprocess.run([sys.executable, '-m', 'railway_engine',
                             'acquisition.stats', 'collect', '--help'],
                            cwd=ROOT, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert 'checkpoint-statistics' in result.stdout


def test_document_worker_has_separate_writer_and_queue_connections():
    env = compose()['services']['worker-doc']['environment']
    assert env['RAIL_DOC_WORKER_DATABASE_URL'] == '${RAIL_DOC_WORKER_DATABASE_URL:-}'
    assert 'RAIL_DATABASE_URL' not in env  # The trusted child factory supplies it per handler.
    assert env['RAIL_JOB_DATABASE_URL'] == '${RAIL_JOB_DATABASE_URL:-}'


def test_default_collection_is_scoped_to_the_engine():
    import tomllib
    config = tomllib.loads((ROOT / 'pyproject.toml').read_text())
    assert config['tool']['pytest']['ini_options']['testpaths'] == ['tests/engine', 'db/tests']


def test_admin_saved_queries_are_enabled_in_default_stack():
    command = compose()['services']['admin']['command']
    assert '--queries-dir=/queries/queries' in command
    assert '--query-timeout=10' in command


def test_missing_reserved_migration_names_owner_and_file(tmp_path):
    folder = tmp_path / 'contracts'
    folder.mkdir()
    (folder / 'migrations.json').write_text(json.dumps({'migrations': [
        {'file': '0021a_catalogue_reference.sql', 'owner': 'K'}]}))
    with pytest.raises(ValueError, match=r'K.*0021a_catalogue_reference.sql'):
        platform().migration_files(tmp_path)


def test_container_builds_include_label_compiler_and_processor_manifests():
    import tomllib
    config = tomllib.loads((ROOT / 'pyproject.toml').read_text())
    assert '**/*.json' in config['tool']['setuptools']['package-data']['railway_engine']
    for image in ('runtime', 'document'):
        text = (ROOT / f'infra/containers/{image}.Dockerfile').read_text()
        ignore = (ROOT / f'infra/containers/{image}.Dockerfile.dockerignore').read_text()
        assert 'COPY labelling ./labelling' in text
        assert '!labelling' in ignore and '!labelling/**' in ignore
        assert '!src/railway_lakehouse' not in ignore


def test_documented_seed_component_spelling():
    result = subprocess.run([sys.executable, '-m', 'railway_engine', 'seed_import', 'import', '--help'],
                            cwd=ROOT, capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr
    assert 'seed_import import' in (ROOT / 'infra/config/README.md').read_text()


def test_first_start_selects_answer_path_and_explicit_fetch_consumers():
    from railway_engine.api.stream import bootstrap
    assert bootstrap.SERVICES == ('rail-evidence','rail-workspace','rail-web','worker-net-express','worker-doc-express','reaper','api','web')


def test_local_values_are_stable_private_and_explicit_values_win(tmp_path):
    from railway_engine.api.stream.bootstrap import local_environment
    state=tmp_path/'dev-db.env'
    first=local_environment({},state)
    second=local_environment({},state)
    assert first['RAIL_POSTGRES_PASSWORD']==second['RAIL_POSTGRES_PASSWORD']
    assert state.stat().st_mode & 0o777 == 0o600
    assert local_environment({'RAIL_API_DATABASE_URL':'explicit'},state)['RAIL_API_DATABASE_URL']=='explicit'
    assert first['RAIL_AGENT_DATABASE_URL']!=first['RAIL_API_DATABASE_URL']


@pytest.mark.parametrize('port', ['RAIL_ACQ_WORKER_DATABASE_URL', 'RAIL_DOC_WORKER_DATABASE_URL', 'RAIL_REVIEW_WORKER_DATABASE_URL'])
def test_dev_requires_scoped_child_ports_before_docker(tmp_path, monkeypatch, port):
    ops = configure_dev(tmp_path, monkeypatch)
    monkeypatch.delenv(port, raising=False)
    def unexpected(*args, **kwargs):
        pytest.fail('missing scoped port must fail before Docker')
    monkeypatch.setattr(ops, 'run', unexpected)
    with pytest.raises(ValueError, match=port):
        ops.full_dev()


@pytest.mark.parametrize('service,port', [('rail-evidence', 'RAIL_EVIDENCE_DATABASE_URL'), ('rail-workspace', 'RAIL_WORKSPACE_DATABASE_URL')])
def test_private_tool_servers_receive_scoped_database_ports(service, port):
    assert compose()['services'][service]['environment'][port] == '${' + port + ':-}'


def test_check_scopes_discovers_both_trees_and_frontend(tmp_path):
    for relative in ("tests/engine/N/test_news.py", "db/tests/AD/test_admin.py",
                     "db/tests/ZZ/check.sql", "web/package.json"):
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("")
    assert platform().check_scopes(tmp_path) == ["AD", "N", "U", "ZZ"]


def test_fixture_prefix_uses_manifest_order_across_owners(tmp_path, monkeypatch):
    from infra.containers import test_support

    entries = [{"file": name, "owner": owner} for name, owner in
               [("0002_first.sql", "DA"), ("0001_second.sql", "BR"),
                ("0003_last.sql", "DA")]]
    (tmp_path / "contracts").mkdir()
    (tmp_path / "db/migrations").mkdir(parents=True)
    (tmp_path / "contracts/migrations.json").write_text(json.dumps({"migrations": entries}))
    for entry in entries:
        (tmp_path / "db/migrations" / entry["file"]).write_text("SELECT 1;")
    monkeypatch.setattr(test_support, "ROOT", tmp_path)
    observed = []
    monkeypatch.setattr(test_support, "migrate", lambda root, url:
                        observed.append([p.name for p in platform().migration_files(root)]))
    test_support.migrate_test_prefix("unused synthetic DSN", "0001_second.sql")
    assert observed == [["0002_first.sql", "0001_second.sql"]]


def test_web_image_sources_import_only_inside_web():
    import fnmatch
    import re
    ignore = (ROOT / 'infra/containers/web.Dockerfile.dockerignore').read_text().splitlines()
    excluded = [p for p in ignore if p.startswith('web/') and not p.startswith('!')]

    def shipped(rel):
        return not any(fnmatch.fnmatch(rel, p) or fnmatch.fnmatch(rel, p.replace('**/', '')) or
                       fnmatch.fnmatch(rel, p + '/*') or fnmatch.fnmatch(rel, p.replace('**/', '') + '/*')
                       for p in excluded)

    web = ROOT / 'web'
    spec = re.compile(r"""(?:from|import)\s*\(?\s*['"](\.{1,2}/[^'"]+)['"]""")
    leaks = []
    for path in sorted((web / 'src').rglob('*')):
        if path.suffix not in {'.ts', '.tsx', '.js', '.jsx', '.cjs', '.mjs'}:
            continue
        rel = path.relative_to(ROOT).as_posix()
        if not shipped(rel):
            continue
        for target in spec.findall(path.read_text()):
            if not (path.parent / target).resolve().is_relative_to(web.resolve()):
                leaks.append(f'{rel} -> {target}')
    assert leaks == []
