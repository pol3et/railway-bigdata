"""Operator qualification: actual PDF export after an explicit synthetic failure.

No database, provider or model weights; each conversion is 512 MiB / one CPU.
The existing pinned test image runs PDF decoding in a separate 1 GiB container.
"""
from datetime import datetime,timezone
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(Path(__file__).parent))
from check_legacy_formats import run
from railway_engine.documents.legacy.boundary import FORMATS,minimal_environment,run_isolated
from railway_engine.documents.legacy.operator_converter import OperatorConverter
from railway_engine.documents.legacy.packet import write_packet,read_packet,read_file


def inventory():
    paths=[*list((ROOT/"src/railway_engine/documents/legacy").glob("*.py")),
        *list((ROOT/"tests/fixtures/legacy").glob("*")),Path(__file__),
        ROOT/"scripts/check_legacy_pdf_worker.py",ROOT/"infra/containers/legacy-converter.Dockerfile"]
    return {p.relative_to(ROOT).as_posix():hashlib.sha256(p.read_bytes()).hexdigest() for p in paths if p.is_file()}


def forced_failure(data,mime,deadline):
    from railway_engine.documents.parse.readers import ReaderUnavailable
    raise ReaderUnavailable("native_reader_failed")


def read_owned_packet(root,entry,image):
    if entry["format"] not in {"doc","xls","ppt"}:raise ValueError("qualification_retained_packet_binding")
    original,conversion=read_packet(Path(root)/entry["format"])
    expected=entry["hashes"][entry["original"]]
    if (hashlib.sha256(original).hexdigest()!=expected or conversion.receipt["image_digest"]!=image
        or conversion.receipt["version"]!="legacy-conversion/2"
        or conversion.receipt["mode"]!="pdf_fallback"):
        raise ValueError("qualification_retained_packet_binding")
    return original,conversion


def main(argv=None):
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--packet-root",type=Path,help="Reuse already retained owned qualification packets; never reconvert.")
    args=cli.parse_args(argv)
    output=ROOT/"output/evidence/legacy-pdf"/(datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid4().hex[:8])
    output.mkdir(parents=True)
    packets=output/"packets";packets.mkdir()
    report=dict(full_acceptance=False,production_enabled=False,source_hashes_before=inventory(),
        qualification="Real PDF export after an injected reader failure; not natural failure/corpus accuracy",passed=False)
    print("Legacy PDF qualification: "+str(output),flush=True)
    try:
        if args.packet_root is not None:
            producer=read_file(args.packet_root/"controls.json",65536)
            report.update(resumed_packet_root=str(args.packet_root.resolve()),
                producer_controls_sha256=hashlib.sha256(producer).hexdigest())
        with (output/"build.txt").open("w",encoding="utf-8") as log:
            if args.packet_root is None:
                run(["docker","build","--file","infra/containers/legacy-converter.Dockerfile","--target","converter",
                     "--tag","rail-legacy-converter:local","."],log)
            converter=run(["docker","image","inspect","rail-legacy-converter:local","--format","{{.Id}}"],log,capture=True)
            parser=run(["docker","image","inspect","rail-parser-tests-parser:latest","--format","{{.Id}}"],log,capture=True)
        assert all(re.fullmatch(r"sha256:[0-9a-f]{64}",value) for value in (converter,parser))
        report["images"]=dict(converter=converter,parser=parser)
        manifest=json.loads((ROOT/"tests/fixtures/legacy/manifest.json").read_text(encoding="utf-8"))
        controls=[]
        for entry in manifest["fixtures"]:
            original=(ROOT/"tests/fixtures/legacy"/entry["original"]).read_bytes()
            assert hashlib.sha256(original).hexdigest()==entry["hashes"][entry["original"]]
            mime=next(m for m,spec in FORMATS.items() if spec[0]==entry["format"])
            if args.packet_root is not None:
                retained,conversion=read_owned_packet(args.packet_root,entry,converter)
                if retained!=original:raise ValueError("qualification_retained_packet_binding")
            else:
                conversion=OperatorConverter(converter,output_root=output/"runtime").convert(original,mime,
                    allow_pdf=True,reader=forced_failure,reader_version="synthetic-forced-failure/1")
            assert conversion.receipt["version"]=="legacy-conversion/2"
            packet=packets/entry["format"]
            write_packet(packet,original,conversion)
            # Only these owned, non-sensitive controls are shared with the
            # non-root qualification container; operator packets stay private.
            packet.chmod(0o755)
            for path in packet.iterdir():path.chmod(0o644)
            controls.append(dict(format=entry["format"],expected_quote=entry["expected_quote"]))
            print(entry["format"]+(": retained packet reused" if args.packet_root is not None else ": isolated native and PDF export retained"),flush=True)
        (packets/"controls.json").write_text(json.dumps(dict(controls=controls,
            source_hashes=report["source_hashes_before"]),ensure_ascii=False)+"\n",encoding="utf-8")
        command=["docker","run","--rm","--pull=never","--name","rail-legacy-"+uuid4().hex,
            "--network=none","--read-only","--user=65532:65532","--cap-drop=ALL","--security-opt=no-new-privileges",
            "--memory=1g","--memory-swap=1g","--cpus=1","--pids-limit=64",
            "--tmpfs","/checkout/output:rw,noexec,nosuid,nodev,size=134217728,mode=1777",
            "--tmpfs","/tmp:rw,noexec,nosuid,nodev,size=67108864,mode=1777",
            "--env","RAIL_TEST_DATABASE_URL=","--env","OMP_NUM_THREADS=1",
            "--workdir","/checkout","--env","PYTHONPATH=/checkout/src:/checkout",
            "--mount",f"type=bind,source={packets.resolve()},target=/qualified,readonly",
            "--mount",f"type=bind,source={output.resolve()},target=/evidence",
        ]
        for path in ("src", "contracts", "config", "scripts", "tests/fixtures/legacy",
                     "infra/containers/legacy-converter.Dockerfile"):
            command += ["--mount", f"type=bind,source={ROOT / path},target=/checkout/{path},readonly"]
        command += [parser,"python","scripts/check_legacy_pdf_worker.py","/qualified","/evidence/worker.json"]
        result=run_isolated(command,timeout=120,limit=8192,env=minimal_environment())
        assert json.loads(result)==dict(passed=3,model_calls=0)
        report["passed"]=True
        print("Three actual PDF exports and bounded source replays passed; no database or models started.",flush=True)
        return 0
    except Exception as exc:
        report["failure_type"]=type(exc).__name__
        report["failure_code"]=str(exc) if re.fullmatch(r"legacy_[a-z0-9_]+",str(exc)) else "qualification_failed"
        print("PDF check failed; inspect the retained logs in "+str(output),flush=True)
        return 1
    finally:
        report["source_hashes_after"]=inventory()
        report["source_unchanged"]=report["source_hashes_before"]==report["source_hashes_after"]
        (output/"result.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":raise SystemExit(main())
