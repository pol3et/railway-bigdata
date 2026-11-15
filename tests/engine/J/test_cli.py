import json
import os
import subprocess
import sys
from pathlib import Path


def test_cli_launch_and_wait(harness):
    harness.runner().register_job(
        "documents", "synthetic", "test.work@1", {"key": "cli"}
    )
    env = os.environ | {
        "RAIL_JOB_DATABASE_URL": harness.runner().dsn,
        "RAIL_WORKSPACE_ID": str(harness.context.workspace_id),
        "PYTHONPATH": str(Path(__file__).resolve().parents[3] / "src"),
    }
    run = subprocess.run(
        [
            sys.executable,
            "-m",
            "railway_engine.jobs",
            "launch",
            "documents",
            "--job",
            "synthetic",
            "--request-id",
            str(harness.context.request_id),
        ],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert run.returncode == 0, run.stderr
    root = json.loads(run.stdout)["root_run_id"]
    wait = subprocess.run(
        [sys.executable, "-m", "railway_engine.jobs", "wait", root, "--timeout", "0"],
        env=env,
        text=True,
        capture_output=True,
        check=False,
    )
    assert wait.returncode == 0, wait.stderr
    assert json.loads(wait.stdout)["status"] == "running"


def test_registry_conformance_runs_owner_tests(tmp_path):
    from railway_engine.jobs.registry import run_conformance

    target = tmp_path / "test_component.py"
    target.write_text(
        "def test_duplicate():\n    assert True\ndef test_killed():\n    assert False\n"
    )
    result = run_conformance(
        [
            {
                "test_ref": {
                    "duplicate": str(target) + "::test_duplicate",
                    "killed": str(target) + "::test_killed",
                }
            }
        ],
        root=tmp_path,
    )
    assert result.returncode != 0
    assert "1 failed, 1 passed" in result.stdout
