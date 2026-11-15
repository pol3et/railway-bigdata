"""P's real component loader with a registered, synthetic input artifact."""

import importlib
import json

import pytest


def test_component_cli_renders_manifest(env, api, tmp_path, monkeypatch, capsys):
    from railway_engine.cli import main

    module = importlib.import_module("railway_engine.documents.images.cli")
    monkeypatch.setenv("RAIL_DATABASE_URL", env["jobs"].dsn)
    monkeypatch.setenv("RAIL_WORKSPACE_ID", env["actor"]["workspace_id"])
    monkeypatch.setattr(module, "configured_storage", lambda: new_store(env))
    path = tmp_path / "request.json"
    path.write_text(json.dumps(env["request"]))
    assert (
        main(
            [
                "component",
                "documents.images",
                "--manifest",
                str(path),
                "--run-id",
                str(env["run_id"]),
            ]
        )
        == 0
    )
    result = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert result["artifact_sha"] == env["original"]["sha256"]
    assert len(result["pages"]) == 3
    assert (
        env["db"]
        .execute("SELECT count(*) FROM raw.artifact WHERE artifact_class='page_image'")
        .fetchone()[0]
        == 6
    )


def new_store(env):
    import psycopg

    from railway_engine.storage import Storage

    return Storage(
        env["store"].root,
        psycopg.connect(env["jobs"].dsn, autocommit=True),
        mount_marker=env["store"].marker,
    )


def test_cli_rejects_unattributed_job(tmp_path, api):
    module = importlib.import_module("railway_engine.documents.images.cli")
    path = tmp_path / "request.json"
    path.write_text("{}")
    with pytest.raises(SystemExit) as exc:
        module.main(["--manifest", str(path)])
    assert exc.value.code == 2
