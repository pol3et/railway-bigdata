"""Operator-run isolation acceptance, using owned marker controls only."""
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import subprocess
import hashlib
import sys
from tempfile import TemporaryDirectory
from uuid import uuid4

from railway_engine.documents.legacy.boundary import run_isolated, isolated_command, minimal_environment
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from infra.containers.legacy_controls.macro_fixture import create_macro_control


def source_inventory():
    names=[ROOT/"src/railway_engine/documents/legacy/in_container.py",Path(__file__),
           ROOT/"infra/containers/legacy-converter.Dockerfile",
           ROOT/"infra/containers/legacy-converter.Dockerfile.dockerignore"]
    names+=list((ROOT/"infra/containers/legacy_controls").glob("*.py"))
    return {str(path.relative_to(ROOT)):hashlib.sha256(path.read_bytes()).hexdigest() for path in names}


def run(command, log, *, capture=False):
    result = subprocess.run(command, cwd=ROOT, stdout=subprocess.PIPE if capture else log,
                            stderr=log, check=False)
    if result.returncode:
        raise RuntimeError("Legacy image preparation failed; inspect the retained build log.")
    return result.stdout.decode().strip() if capture else None



def macro_control_passed(mode,value):
    if (value.get("version")!="legacy-probe/1" or value.get("control_scope")!="global_user_profile_basic"
            or type(value.get("marker_created")) is not bool or type(value.get("process_timed_out")) is not bool):
        return False
    # This control invokes an application/profile macro. It need not export a
    # document; a live blocked request may remain in LibreOffice's event loop.
    alive=value["process_timed_out"] or value.get("exit_code")==0
    if mode=="macro-positive":
        return alive and value["marker_created"] is True
    if mode=="macro-blocked":
        return alive and value["marker_created"] is False
    return False


def main():
    output = ROOT/"output/evidence/legacy-isolation"/(datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")+"-"+uuid4().hex[:8])
    output.mkdir(parents=True)
    report = dict(full_acceptance=False, production_enabled=False, checks=[])
    report["source_hashes_before"]=source_inventory()
    print("Legacy isolation checks: "+str(output), flush=True)
    try:
        with (output/"build.txt").open("w", encoding="utf-8") as log:
            run(["docker","build","--file","infra/containers/legacy-converter.Dockerfile","--target","qualification","--tag","rail-legacy-qualification:local","."],log)
            image = run(["docker","image","inspect","rail-legacy-qualification:local","--format","{{.Id}}"],log,capture=True)
        assert re.fullmatch(r"sha256:[0-9a-f]{64}",image)
        report["qualification_image"] = image
        with TemporaryDirectory(prefix="control-",dir=output) as temporary:
            directory=Path(temporary).resolve()
            assert directory.is_relative_to(output.resolve())
            directory.chmod(0o755)
            source=directory/"input.bin"
            source.write_bytes(b"owned read-only control")
            source.chmod(0o644)
            macro=directory/"input.odt"
            macro.write_bytes(create_macro_control())
            macro.chmod(0o644)
            (output/"macro-control.odt").write_bytes(macro.read_bytes())
            def invoke(mode,timeout=60,limit=8192):
                return run_isolated(isolated_command(image,directory,mode,"rail-legacy-"+uuid4().hex),
                                    timeout=timeout,limit=limit,env=minimal_environment())
            value=json.loads(invoke("limits"))
            assert value==dict(version="legacy-probe/1", network_blocked=True, input_write_blocked=True,
                              root_write_blocked=True, file_limit_observed=True)
            report["checks"].append(dict(check="network_readonly_file_limit",passed=True))
            for mode,code,timeout,limit in [("timeout","legacy_conversion_timeout",2,8192),
                                          ("output","legacy_response_limit",60,1024)]:
                try:
                    invoke(mode,timeout,limit)
                except ValueError as exc:
                    assert str(exc)==code
                else:
                    raise AssertionError("Resource refusal was not observed")
                report["checks"].append(dict(check=mode+"_and_cleanup",passed=True))
            macro_checks=[]
            for mode,expected in [("macro-positive",True),("macro-blocked",False)]:
                value=json.loads(invoke(mode))
                (output/(mode+".json")).write_text(json.dumps(value,indent=2)+"\n",encoding="utf-8")
                passed=macro_control_passed(mode,value)
                macro_checks.append(passed)
                report["checks"].append(dict(check=mode,passed=passed))
            assert all(macro_checks)
        report["isolation_controls_passed"]=True
        print("Isolation controls passed for this test image; production rollout remains gated.",flush=True)
        return 0
    except Exception as exc:
        report["failure_type"]=type(exc).__name__
        report["failure_code"]=str(exc) if re.fullmatch(r"legacy_[a-z0-9_]+",str(exc)) else "security_control_not_qualified"
        print("Isolation check incomplete. Evidence: "+str(output),flush=True)
        return 1
    finally:
        report["source_hashes_after"]=source_inventory()
        report["source_hashes_matched"]=(report["source_hashes_before"]==report["source_hashes_after"])
        (output/"result.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")


if __name__=="__main__":
    raise SystemExit(main())
