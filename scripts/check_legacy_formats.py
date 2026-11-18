"""Build the staged images and check three owned legacy roundtrips; no database."""
import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

for key, value in dict(OMP_NUM_THREADS="1", MKL_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1",
    HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", TOKENIZERS_PARALLELISM="false").items():
    os.environ[key] = value

from railway_engine.documents.legacy.boundary import LegacyConverter, FORMATS, isolated_command, run_isolated, minimal_environment, MAX_RESPONSE

ROOT = Path(__file__).resolve().parents[1]
ENGINE = ROOT


def run(command, log, *, capture=False):
    result = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE if capture else log,
                            stderr=log, check=False)
    if result.returncode:
        raise RuntimeError("Legacy image preparation failed; inspect the retained build log.")
    return result.stdout.decode().strip() if capture else None


def main():
    output = ROOT / "output/evidence/legacy-formats" / (datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid4().hex[:8])
    output.mkdir(parents=True)
    print("Legacy qualification output: " + str(output), flush=True)
    report = dict(full_acceptance=False, production_enabled=False, qualification="Owned synthetic format roundtrips only; hostile macro/resource and publication tests still required", results=[])
    try:
        with (output / "build.txt").open("w", encoding="utf-8") as log:
            for target, tag in [("fixture-author", "rail-legacy-fixture-author:local"), ("converter", "rail-legacy-converter:local")]:
                print("Preparing " + target + " image (first build downloads LibreOffice)...", flush=True)
                run(["docker", "build", "--file", "infra/containers/legacy-converter.Dockerfile", "--target", target, "--tag", tag, "."], log)
            converter = run(["docker", "image", "inspect", "rail-legacy-converter:local", "--format", "{{.Id}}"], log, capture=True)
            author = run(["docker", "image", "inspect", "rail-legacy-fixture-author:local", "--format", "{{.Id}}"], log, capture=True)
        assert re.fullmatch(r"sha256:[0-9a-f]{64}", converter) and re.fullmatch(r"sha256:[0-9a-f]{64}", author)
        fixtures = json.loads((ENGINE / "tests/fixtures/native/manifest.json").read_text(encoding="utf-8"))["fixtures"]
        from railway_engine.documents.native.sources import extract_source, anchor, replay_many
        from railway_engine.documents.native.docling_reader import convert_native
        from railway_engine.documents.legacy.boundary import classify
        for mime, (extension, modern, target_mime, _) in FORMATS.items():
            fixture = next(f for f in fixtures if f["format"] == modern)
            raw = (ENGINE / "tests/fixtures/native" / fixture["path"]).read_bytes()
            assert hashlib.sha256(raw).hexdigest() == fixture["sha256"]
            with TemporaryDirectory(prefix="author-", dir=output) as temporary:
                directory = Path(temporary).resolve()
                assert directory.is_relative_to(output.resolve())
                directory.chmod(0o755)
                path = directory / ("input."+modern)
                path.write_bytes(raw)
                path.chmod(0o644)
                reply = json.loads(run_isolated(isolated_command(author, directory, modern, "rail-legacy-"+uuid4().hex),
                    timeout=60, limit=MAX_RESPONSE, env=minimal_environment()))
            assert reply["version"] == "legacy-fixture-author/1" and reply["source_sha256"] == fixture["sha256"]
            original = base64.b64decode(reply["content"], validate=True)
            assert hashlib.sha256(original).hexdigest() == reply["sha256"] and reply["extension"] == extension
            classify(original, mime)
            (output / ("synthetic."+extension)).write_bytes(original)
            converted = LegacyConverter(converter, output_root=output/"runtime").convert(original, mime)
            source = extract_source(converted.converted, target_mime)
            locations = [anchor(source, f, 0, min(1800,len(f["text"]))) for f in source["fragments"] if f["text"]]
            assert replay_many(converted.converted, locations) == [loc["quote"]["exact"] for loc in locations]
            assert any(fixture["expected_quote"] in f["text"] for f in source["fragments"])
            backend = convert_native(converted.converted, target_mime)
            assert backend["pipeline"] == "SimplePipeline" and backend["model_calls"] == 0
            assert fixture["expected_quote"] in json.dumps(backend["document"], ensure_ascii=False)
            (output / ("converted."+modern)).write_bytes(converted.converted)
            (output / (extension+"-receipt.json")).write_text(json.dumps(converted.receipt,indent=2)+"\n",encoding="utf-8")
            report["results"].append(dict(format=extension, original_sha=reply["sha256"],
                converted_sha=converted.receipt["converted_sha256"], exact_quote_replayed=True, model_calls=0))
            print(extension + ": original -> native -> exact source replay passed", flush=True)
        report["images"] = dict(converter=converter, fixture_author=author)
        print("Three format roundtrips passed. Production/hostile-input acceptance remains pending.", flush=True)
        return 0
    except Exception as exc:
        report["failure_type"] = type(exc).__name__
        report["failure_code"] = str(exc) if re.fullmatch(r"legacy_[a-z0-9_]+", str(exc)) else "check_failed"
        print("Legacy check failed. Retained evidence: " + str(output), flush=True)
        return 1
    finally:
        (output / "result.json").write_text(json.dumps(report, indent=2)+"\n",encoding="utf-8")


if __name__ == "__main__":
    raise SystemExit(main())
