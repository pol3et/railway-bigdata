"""Named smoke cases execute the real SQL and adapter regressions."""

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys

CASES = {
    "accepted": [
        "db/tests/AR/test_links.py::test_about_and_yes_round_trip",
        "db/tests/AR/test_manifest.py::test_evidence_tools_and_source_table",
    ],
    "unreviewed": [
        "db/tests/AR/test_manifest.py::test_unreviewed_values_and_direct_reads_are_excluded"
    ],
    "reversal": [
        "db/tests/AR/test_manifest.py::test_project_freezes_inference_and_human_reversal"
    ],
    "roles": ["db/tests/AR/test_permissions.py"],
    "legacy": ["tests/engine/AR/test_coverage.py"],
}


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--cases", required=True)
    p.add_argument("--out", required=True)
    a = p.parse_args(argv)
    selected = a.cases.split(",")
    if any(c not in CASES for c in selected):
        p.error("unknown smoke case")
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    scratch = Path.home() / ".cache/agents/pytest/b-audit-review/smoke"
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        *[path for c in selected for path in CASES[c]],
        "--basetemp",
        str(scratch),
    ]
    result = subprocess.run(
        command,
        env=dict(os.environ, RAIL_TEST_LANE="AR"),
        text=True,
        capture_output=True,
    )
    (out / "pytest.txt").write_text(result.stdout + result.stderr)
    report = dict(
        cases=selected,
        command=command,
        exit_code=result.returncode,
        synthetic=True,
        real_tasks_completed=0,
    )
    (out / "checks.json").write_text(json.dumps(report, indent=2) + "\n")
    print(result.stdout)
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
