import json
from psycopg.conninfo import make_conninfo


def test_cli_configure_setup_health_status_pause_without_run(chain, db, tmp_path, monkeypatch, capsys):
    from railway_engine.refresh.cli import main
    monkeypatch.setenv("RAIL_MIGRATOR_DATABASE_URL", db.info.dsn)
    monkeypatch.setenv("RAIL_JOB_DATABASE_URL", make_conninfo(db.info.dsn, options="-c role=job_runner"))
    monkeypatch.setenv("RAIL_ADMIN_RO_DATABASE_URL", make_conninfo(db.info.dsn, options="-c role=admin_ro"))
    path = tmp_path / "refresh.json"
    assert main(["configure", "--workspace", "system", "--output", str(path)]) == 0
    assert json.loads(path.read_text())["workspace_id"] == str(chain.context.workspace_id)
    assert main(["setup", "--config", str(path)]) == 0
    assert main(["health", "--config", str(path)]) == 1
    assert main(["status", "--config", str(path)]) == 0
    assert main(["pause", "--config", str(path)]) == 0
    assert main(["resume", "--config", str(path)]) == 0
    assert db.execute("SELECT count(*) AS n FROM ops.run").fetchone()["n"] == 0


def test_cli_sanitizes_connection_failure(tmp_path, monkeypatch, capsys):
    from railway_engine.refresh.cli import main
    from .test_config import BODY
    path = tmp_path / "refresh.json"
    path.write_text(json.dumps(BODY))
    monkeypatch.setenv("RAIL_JOB_DATABASE_URL", "invalid=sensitive-sentinel")
    assert main(["health", "--config", str(path)]) == 1
    assert "sensitive-sentinel" not in capsys.readouterr().out
