import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def test_cli_missing_database_is_explicit():
    env = {
        k: v
        for k, v in os.environ.items()
        if k
        not in (
            "RAIL_ADMIN_RO_DATABASE_URL",
            "RAIL_MIGRATOR_DATABASE_URL",
            "RAIL_EVIDENCE_DATABASE_URL",
        )
    }
    result = subprocess.run(
        [sys.executable, "-m", "railway_engine", "catalogue", "validate"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 2
    assert "RAIL_ADMIN_RO_DATABASE_URL" in result.stderr
