"""Test-only runner: retain each lane's output and never hide an unavailable scope."""

import json
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_SCOPES=("A","E","N","F","R","contracts")
SCOPES=("A","E","N","F","R","D","Q","J","JS","TF","K","contracts")


def check_commands(*, full=False):
    commands = {lane: [sys.executable, "infra/containers/platform_ops.py", "check", lane, "-q"]
                for lane in SCOPES if lane!="contracts"}
    commands["contracts"] = [sys.executable, "-m", "pytest", "-q", "tests/engine/C"]
    if not full:
        commands["F"] += ["-m", "not local_model"]
    return commands


def cgroup_mib(name, *, root=Path("/sys/fs/cgroup")):
    try:
        return round(int((root / name).read_text().strip()) / (1024 * 1024), 2)
    except (OSError, ValueError):
        return None


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scope", action="append", choices=SCOPES)
    parser.add_argument("--full", action="store_true", help="Include local-model tests; default is light.")
    args = parser.parse_args(argv)
    selected = args.scope or DEFAULT_SCOPES
    if sys.platform != "linux":
        raise SystemExit("Use the Linux test container; production storage needs POSIX.")
    # Existing E/N/F fixtures require this path. This is a disposable synthetic
    # fixture store, never a claim that a production/external T9 is mounted.
    drive = Path.home() / "t9"
    drive.mkdir(parents=True, exist_ok=True)
    (drive / "README.md").write_text("SYNTHETIC TEST STORE ONLY; no production data.\n")
    profile = "full" if args.full else "light"
    output = ROOT / "output/evidence/parser-checks" / profile
    output.mkdir(parents=True, exist_ok=True)
    commands = check_commands(full=args.full)
    if selected:
        commands = {scope: commands[scope] for scope in dict.fromkeys(selected)}
    report_name = "results" + ("-" + "-".join(commands) if args.scope else "") + ".json"
    results = []
    # Record which sources/tests actually entered the built image. The host may
    # continue editing while Docker builds; acceptance must refer to this copy.
    # Include declarative profiles, retained fixture oracles, database migrations,
    # and the generic intake/viewer code: a statistics receipt must bind the
    # actual configuration and bytes it checked, not just document Python files.
    hashed = sorted({path for folder in (
        "src/railway_engine", "tests/engine", "tests/fixtures/A", "tests/fixtures/native", "tests/fixtures/legacy", "contracts",
        "db/tests", "db/migrations", "config/statistics", "config/catalogue/proposals",
        "scripts", "infra/containers",
    ) for path in (ROOT / folder).rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc"})
    hashed += [ROOT / name for name in ("pyproject.toml", "uv.lock", ".gitattributes")]
    source_hashes = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
                     for path in hashed}
    for lane, command in commands.items():
        print(f"Running {lane}; output: {output / (lane + '.txt')}", flush=True)
        with (output / (lane + ".txt")).open("w") as log:
            process = subprocess.run(command, cwd=ROOT, stdout=log, stderr=subprocess.STDOUT,
                                     env={**os.environ, "RAIL_TEST_LANE": lane})
        results.append({"scope": lane, "command": command, "exit_code": process.returncode,
                        "container_peak_mib": cgroup_mib("memory.peak")})
        (output / report_name).write_text(json.dumps({
            "fixture_store": "synthetic container-local store, not production T9",
            "offline_model_cache": os.environ.get("RAIL_MODEL_CACHE_ROOT"),
            "ocr_test_mode": "local_pinned_tesseract" if os.environ.get("RAIL_TEST_OCR_LOCAL")=="1" else "external_ocr_container",
            "test_profile": profile,
            "excluded_markers": [] if args.full else ["local_model"],
            "full_acceptance": bool(args.full and set(commands) == {"A", "E", "N", "F", "R", "contracts"}
                                    and len(results) == 6 and all(row["exit_code"] == 0 for row in results)),
            "container_memory_limit_mib": cgroup_mib("memory.max"),
            "memory_measurement": "Cgroup lifetime high-water mark, including file cache; excludes Docker VM/build.",
            "source_hashes": source_hashes,
            "results": results,
        }, indent=2) + "\n")
        print(f"{lane}: exit {process.returncode}", flush=True)
    return int(any(row["exit_code"] for row in results))


if __name__ == "__main__":
    raise SystemExit(main())
