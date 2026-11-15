"""P's fixed component loader must reach TW without a shared CLI edit."""

from railway_engine.cli import main


def test_component_does_not_start_without_private_database_url(
    implementation, monkeypatch, capsys
):
    monkeypatch.delenv("RAIL_WORKSPACE_DATABASE_URL", raising=False)
    assert main(["tools.workspace", "serve"]) == 78
    assert "RAIL_WORKSPACE_DATABASE_URL" in capsys.readouterr().err


def test_health_command_checks_a_running_service(implementation):
    assert (
        main(["tools.workspace", "health", "--host", "127.0.0.1", "--port", "1"]) != 0
    )
