"""Launch isolated Docker checks with a persistent, readable startup log."""

import argparse
import os
import json
import re
from pathlib import Path
import subprocess

SCOPES=("A","E","N","F","R","D","Q","J","JS","TF","K","contracts")


def local_image_id(name):
    result=subprocess.run(["docker","image","inspect",name,"--format","{{.Id}}"],
                          stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,text=True,timeout=20)
    value=result.stdout.strip()
    return value if result.returncode==0 and re.fullmatch(r"sha256:[0-9a-f]{64}",value) else None


def invoke(command, log):
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          text=True, encoding="utf-8", errors="replace") as process:
        for line in process.stdout:
            print(line, end="", flush=True)
            log.write(line)
            log.flush()
        return process.wait()


def launch(root, *, model_cache=None, scopes=None, full=False, invoke=invoke,
           reuse_environment=False,read_image=local_image_id,with_ocr=False,refresh_locked_environment=False):
    root = Path(root).resolve()
    if full and model_cache is None:
        local_cache = root.parent / "parser-model-assets"
        if (local_cache / "offline-assets.json").is_file():
            model_cache = local_cache
    profile = "full" if full else "light"
    output = root / "output/evidence/parser-checks" / profile
    output.mkdir(parents=True, exist_ok=True)
    log_path = output / "launcher.txt"
    print(f"Parser checks. Startup log: {log_path}", flush=True)
    compose = ["docker", "compose", "--env-file", os.devnull, "-p", "rail-parser-tests",
               "--parallel", "1",
               "-f", str(root / "infra/containers/compose.parser-tests.yaml")]
    if full:
        compose += ["-f", str(root / "infra/containers/compose.parser-full-tests.yaml")]
    mounts = ["--volume", f"{output}:/app/output/evidence/parser-checks/{profile}"]
    started = False
    with log_path.open("w", encoding="utf-8") as log:
        def message(text):
            print(text, flush=True)
            log.write(text + "\n")
            log.flush()

        try:
            selected = scopes or ["A", "E", "N", "F", "R", "contracts"]
            if any(scope not in SCOPES for scope in selected):
                raise ValueError("Unknown parser test scope")
            if model_cache is not None and not full:
                raise ValueError("Use --full to enable the local-model checks and cache.")
            if full and "F" in selected and model_cache is None:
                raise ValueError("Full F checks require a verified --model-cache (or ../parser-model-assets).")
            message(f"Profile: {profile}. " + (
                "Includes local model tests; parser limit 6 GiB, database 512 MiB."
                if full else "Local model tests excluded; parser limit 2 GiB, database 512 MiB."
            ))
            if "RAIL_TEST_POSTGRES_PORT" in os.environ:
                raise ValueError("Unset RAIL_TEST_POSTGRES_PORT; only RAIL_TEST_DATABASE_URL is used.")
            if model_cache is not None:
                cache = Path(model_cache).resolve(strict=True)
                if not (cache / "offline-assets.json").is_file():
                    raise ValueError("Model cache must include its real offline-assets.json inventory.")
                mounts += ["--volume", f"{cache}:/models:ro", "--env", "RAIL_MODEL_CACHE_ROOT=/models"]
                message(f"Using local test model cache read-only: {cache}")
            message("Checking Docker access...")
            if invoke(["docker", "version", "--format", "{{.Server.Version}}"], log):
                message("Docker is inaccessible in this session; database checks have not started.")
                return 1
            if reuse_environment:
                base=read_image("rail-parser-tests-parser:latest")
                if base is None:
                    message("Cached test environment is unavailable. No dependency build was started.")
                    return 1
                tag="rail-parser-test-base:sha256-"+base.removeprefix("sha256:")
                if invoke(["docker","tag",base,tag],log) or read_image(tag)!=base:
                    message("Cannot pin the cached environment; no test build was started.")
                    return 1
                override=output/"reuse-build.json"
                override.write_text(json.dumps(dict(services=dict(parser=dict(build=dict(context=str(root),
                    dockerfile="infra/containers/parser-reuse.Dockerfile",args=dict(PARSER_BASE_IMAGE=tag))))),indent=2)+"\n")
                compose += ["-f",str(override)]
                message("Reusing local environment "+base+"; locked synchronization is offline. Dependencies will not be downloaded.")
            else:
                message("Building the pinned Linux environment; first build downloads locked dependencies...")
            if with_ocr:
                override=output/"ocr-build.json"
                override.write_text(json.dumps(dict(services=dict(parser=dict(
                    build=dict(args=dict(PARSER_TEST_OCR="1")),environment=dict(RAIL_TEST_OCR_LOCAL="1")))),indent=2)+"\n")
                compose += ["-f",str(override)]
                message("Explicit OCR qualification: pinned Tesseract/language/font packages installed once in the test image; no Docker socket or model weights.")
            if refresh_locked_environment:
                if not reuse_environment:raise ValueError("Locked refresh requires the cached test environment.")
                override=output/"sync-build.json"
                override.write_text(json.dumps(dict(services=dict(parser=dict(
                    build=dict(args=dict(PARSER_SYNC_OFFLINE="0"))))),indent=2)+"\n")
                compose += ["-f",str(override)]
                message("Explicit frozen dependency refresh: retain installed packages and download only missing locked packages. No model weights.")
            if invoke([*compose, "build", "parser"], log):
                message("Test image build failed; database checks have not started.")
                return 1
            started = True
            if invoke([*compose, "up", "-d", "--wait", "--wait-timeout", "90", "db"], log):
                message("The isolated test database did not become ready.")
                return 1
            message("Running " + ", ".join(selected) + ". Each scope writes a separate log.")
            command = [*compose, "run", "--rm", *mounts, "parser", "python", "scripts/parser_checks.py"]
            if full:
                command += ["--full"]
            for scope in dict.fromkeys(scopes or []):
                command += ["--scope", scope]
            result = invoke(command, log)
            message(f"Checks exited with code {result}. Results: {output}")
            return result
        except (OSError, ValueError,subprocess.TimeoutExpired) as exc:
            message(str(exc))
            return 1
        finally:
            if started:
                message("Stopping the isolated test database; retaining evidence and its volume.")
                invoke([*compose, "stop", "db"], log)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-cache", "-ModelCache", type=Path)
    parser.add_argument("--scope", action="append", choices=SCOPES)
    parser.add_argument("--full", action="store_true", help="Include memory-heavy local model tests (6 GiB parser cap).")
    parser.add_argument("--reuse-environment",action="store_true",help="Reuse the installed local test image; no dependency downloads.")
    parser.add_argument("--with-ocr",action="store_true",help="Install pinned system OCR packages for the real Q scan test; no daemon mount.")
    parser.add_argument("--refresh-locked-environment",action="store_true",help="Allow missing frozen packages in the cached image; no version upgrades or model weights.")
    args = parser.parse_args()
    return launch(Path(__file__).resolve().parents[1], model_cache=args.model_cache, scopes=args.scope, full=args.full,
                  reuse_environment=args.reuse_environment,with_ocr=args.with_ocr,
                  refresh_locked_environment=args.refresh_locked_environment)


if __name__ == "__main__":
    raise SystemExit(main())
