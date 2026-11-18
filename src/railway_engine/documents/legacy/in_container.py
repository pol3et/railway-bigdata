"""Image entry point: no host paths, credentials, network or daemon access."""
import base64
import hashlib
import json
import os
import re
from pathlib import Path
import subprocess
import sys
import time

MAX_BYTES = 32*1024*1024
FORMATS = {
    "doc": ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    "xls": ("xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "ppt": ("pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation"),
}
PROFILE = '''<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting">
<prop oor:name="DisableMacrosExecution" oor:op="fuse" oor:finalized="true"><value>true</value></prop>
<prop oor:name="MacroSecurityLevel" oor:op="fuse" oor:finalized="true"><value>3</value></prop>
<prop oor:name="SecureURL" oor:op="fuse" oor:finalized="true"><value/></prop>
</item></oor:items>
'''


def fresh_profile(path):
    if path.exists():
        raise ValueError("legacy_profile_not_fresh")
    (path / "user").mkdir(parents=True)
    (path / "user/registrymodifications.xcu").write_text(PROFILE, encoding="utf-8")
    return path


def validate_native_failure(value):
    if (not isinstance(value,dict) or set(value)!={"stage","code","artifact_sha256","reader_version"}
        or value["stage"]!="native_reader" or value["code"]!="native_reader_failed"
        or not isinstance(value["artifact_sha256"],str) or not re.fullmatch(r"[0-9a-f]{64}",value["artifact_sha256"])
        or not isinstance(value["reader_version"],str) or len(value["reader_version"])>128
        or not re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+",value["reader_version"])):
        raise ValueError("legacy_native_failure_proof")
    return value


def convert_file(source, extension, work, *, allow_pdf=False, runner=subprocess.run, version, native_failure=None):
    if extension not in FORMATS:
        raise ValueError("legacy_media_unsupported")
    if native_failure is not None:
        if not allow_pdf:raise ValueError("legacy_pdf_fallback_not_authorized")
        validate_native_failure(native_failure)
    raw = source.read_bytes()
    if not 0 < len(raw) <= MAX_BYTES:
        raise ValueError("legacy_input_limit")
    profile = fresh_profile(work / "profile")
    output = work / "out"
    output.mkdir()
    env = dict(PATH="/usr/bin:/bin", HOME=str(work), LANG="C.UTF-8", LC_ALL="C.UTF-8",
               SAL_USE_VCLPLUGIN="svp", OMP_NUM_THREADS="1", OPENBLAS_NUM_THREADS="1")
    deadline = time.monotonic()+45
    native, native_mime = FORMATS[extension]
    candidates=([("pdf","application/pdf")] if native_failure is not None else
                [(native,native_mime), *([("pdf","application/pdf")] if allow_pdf else [])])
    for target, mime in candidates:
        remaining = deadline-time.monotonic()
        if remaining <= 0:
            raise ValueError("legacy_worker_timeout")
        command = ["/usr/bin/libreoffice", "-env:UserInstallation="+profile.as_uri(), "--headless", "--nologo",
            "--nodefault", "--norestore", "--convert-to", target, "--outdir", str(output), str(source)]
        try:
            completed = runner(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=remaining, env=env, check=False)
        except subprocess.TimeoutExpired:
            raise ValueError("legacy_worker_timeout") from None
        path = output / (source.stem+"."+target)
        if completed.returncode == 0 and not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= MAX_BYTES:
            data = path.read_bytes()
            return dict(version="legacy-conversion/2" if native_failure is not None else "legacy-conversion/1", original_sha256=hashlib.sha256(raw).hexdigest(),
                converted_sha256=hashlib.sha256(data).hexdigest(), converted_media_type=mime,
                converter_version=version, mode="native" if target == native else "pdf_fallback",
                native_failure=None if target == native else native_failure if native_failure is not None else "native_conversion_failed",
                content=base64.b64encode(data).decode("ascii"))
    raise ValueError("legacy_native_and_fallback_failed" if allow_pdf else "legacy_native_conversion_failed")


def check_isolation():
    if not sys.platform.startswith("linux") or os.geteuid() != 65532:
        raise ValueError("legacy_isolation_unqualified")
    status = Path("/proc/self/status").read_text()
    fields = dict(line.split(":",1) for line in status.splitlines() if ":" in line)
    if fields.get("NoNewPrivs", "").strip() != "1" or int(fields.get("CapEff", "0").strip(), 16) != 0:
        raise ValueError("legacy_isolation_unqualified")
    if {p.name for p in Path("/sys/class/net").iterdir()} != {"lo"}:
        raise ValueError("legacy_isolation_unqualified")
    group = Path("/sys/fs/cgroup")
    if int((group/"memory.max").read_text()) > 512*1024*1024 or int((group/"pids.max").read_text()) > 64:
        raise ValueError("legacy_isolation_unqualified")
    quota, period = (group/"cpu.max").read_text().split()
    if quota == "max" or int(quota) > int(period):
        raise ValueError("legacy_isolation_unqualified")
    mounts = {line.split()[4]:set(line.split()[5].split(",")) for line in Path("/proc/self/mountinfo").read_text().splitlines()}
    if "ro" not in mounts.get("/", set()) or "ro" not in mounts.get("/input", set()):
        raise ValueError("legacy_isolation_unqualified")


def main():
    import resource
    check_isolation()
    resource.setrlimit(resource.RLIMIT_CPU, (45,45))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_BYTES,MAX_BYTES))
    resource.setrlimit(resource.RLIMIT_NOFILE, (128,128))
    if len(sys.argv) not in {2,3} or sys.argv[1] not in FORMATS:
        raise ValueError("legacy_arguments")
    failure=None
    if len(sys.argv)==3 and sys.argv[2]!="--allow-pdf":
        prefix="--native-reader-failure="
        if not sys.argv[2].startswith(prefix) or len(sys.argv[2])>2048:raise ValueError("legacy_arguments")
        failure=validate_native_failure(json.loads(base64.b64decode(sys.argv[2][len(prefix):],altchars=b'-_',validate=True)))
    version = subprocess.run(["/usr/bin/libreoffice", "--version"], stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=5, check=True,
        env=dict(PATH="/usr/bin:/bin", HOME="/work", LANG="C.UTF-8")).stdout.decode("utf-8").strip()
    if not version.startswith("LibreOffice ") or len(version) > 200:
        raise ValueError("legacy_version_unavailable")
    value = convert_file(Path("/input/input."+sys.argv[1]), sys.argv[1], Path("/work"),
                         allow_pdf=len(sys.argv)==3, version=version, native_failure=failure)
    sys.stdout.write(json.dumps(value, separators=(",", ":")))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        allowed = {"legacy_isolation_unqualified", "legacy_worker_timeout", "legacy_native_conversion_failed",
                   "legacy_native_and_fallback_failed", "legacy_version_unavailable", "legacy_native_failure_proof", "legacy_pdf_fallback_not_authorized"}
        code = str(exc) if isinstance(exc, ValueError) and str(exc) in allowed else "legacy_worker_failed"
        sys.stdout.write(json.dumps(dict(version="legacy-error/1", code=code)))
        sys.stderr.write("legacy_conversion_failed\n")
        raise SystemExit(1)
