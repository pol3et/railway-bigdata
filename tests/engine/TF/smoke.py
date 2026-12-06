"""Standard-library runner; isolated TF services, shared test DB, zero model spend."""
import argparse
import json
import os
from pathlib import Path
import subprocess

ROOT = Path(__file__).resolve().parents[3]
PROJECT = "rail-b-truth-tf"
PORT = 55467


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", default=PROJECT, choices=[PROJECT])
    parser.add_argument("--postgres-port", type=int, default=PORT, choices=[PORT])
    parser.add_argument("--case", choices=["all", "units", "contracts", "regressions", "system"], default="all")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    if not args.out.is_absolute():
        parser.error("--out must be an absolute text-evidence directory")
    for package in ("pytest", "_pytest", "pluggy", "iniconfig", "packaging", "pygments"):
        if not (ROOT / ".venv/lib/python3.12/site-packages" / package).is_dir():
            raise RuntimeError("Run uv sync --frozen --extra test --no-dev before smoke; no installation occurs in containers")
    marker = Path.home() / "railway-data/README.md"
    if not marker.is_file():
        raise RuntimeError("T9 is unavailable; no local data fallback")
    data = Path.home() / "railway-data/b-truth-tf"
    data.mkdir(parents=True, exist_ok=True)
    lane_marker = data / "README.md"
    if lane_marker.is_symlink():
        raise RuntimeError("Lane mount marker must not redirect to another file")
    lane_marker.write_text("Isolated TF test data on T9; host ~/railway-data/README.md checked before launch.\n")
    args.out.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ, RAIL_TRUTH_EVIDENCE_DIR=str(args.out), RAIL_TRUTH_DATA=str(data))
    compose = ["docker", "compose", "--env-file", os.devnull, "-p", PROJECT,
               "-f", str(Path(__file__).with_name("compose.truth.yaml"))]
    results = {}
    def run(name, command):
        with (args.out / (name + ".txt")).open("w") as output:
            done = subprocess.run([*compose, *command], cwd=ROOT, env=env, stdout=output,
                                  stderr=subprocess.STDOUT, check=False)
        results[name] = done.returncode
        with (args.out / "commands.log").open("a") as log:
            log.write(" ".join([*compose, *command]) + f" -> exit {done.returncode}\n")
        print(f"{name}: exit {done.returncode}", flush=True)
        return done.returncode
    try:
        if args.case in ("all", "units"):
            for lane in ("TC", "TI", "TF"):
                run("S" + str(("TC", "TI", "TF").index(lane) + 1), ["run", "--rm", "tests", "./scripts/check", lane])
        if args.case in ("all", "contracts"):
            run("S4", ["run", "--rm", "tests", "python", "contracts/generate.py", "--target", "python", "--check"])
            run("S6", ["run", "--rm", "tests", "python", "contracts/check.py"])
        if args.case in ("all", "regressions"):
            for lane in ("T", "A", "B", "TE", "TW", "V", "RR", "F"):
                run("regression-" + lane, ["run", "--rm", "tests", "./scripts/check", lane])
        if args.case in ("all", "system"):
            if run("S5-start", ["up", "-d", "--wait", "db"]) == 0:
                if run("S5-setup", ["run", "--rm", "tests", "python", "tests/engine/TF/system.py", "setup"]) == 0:
                    if run("S5-services", ["up", "-d", "--wait", "evidence", "workspace"]) == 0:
                        run("S5", ["run", "--rm", "tests", "python", "tests/engine/TF/system.py", "run"])
    finally:
        run("cleanup", ["down", "--volumes", "--remove-orphans"])
        (args.out / "smoke-results.json").write_text(json.dumps(results, indent=2) + "\n")
    return int(any(results.values()))


if __name__ == "__main__":
    raise SystemExit(main())
