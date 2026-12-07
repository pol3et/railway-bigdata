"""Test-image-only export of our owned modern controls to legacy fixtures."""
import base64
import hashlib
import json
from pathlib import Path
import resource
import subprocess
import sys

from in_container import check_isolation, fresh_profile, MAX_BYTES

TARGETS = {"docx":("doc", "MS Word 97"), "xlsx":("xls", "MS Excel 97"), "pptx":("ppt", "MS PowerPoint 97")}


def main():
    check_isolation()
    resource.setrlimit(resource.RLIMIT_CPU, (45,45))
    resource.setrlimit(resource.RLIMIT_FSIZE, (MAX_BYTES,MAX_BYTES))
    resource.setrlimit(resource.RLIMIT_NOFILE, (128,128))
    if len(sys.argv) != 2 or sys.argv[1] not in TARGETS:
        raise ValueError("fixture_author_arguments")
    extension = sys.argv[1]
    target, filter_name = TARGETS[extension]
    source = Path("/input/input."+extension)
    if not 0 < source.stat().st_size <= MAX_BYTES or source.is_symlink():
        raise ValueError("fixture_author_input")
    profile = fresh_profile(Path("/work/profile"))
    output = Path("/work/out")
    output.mkdir()
    subprocess.run(["/usr/bin/libreoffice", "-env:UserInstallation="+profile.as_uri(), "--headless", "--nologo",
        "--nodefault", "--norestore", "--convert-to", target+":"+filter_name, "--outdir", str(output), str(source)],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=40, check=True,
        env=dict(PATH="/usr/bin:/bin", HOME="/work", LANG="C.UTF-8", SAL_USE_VCLPLUGIN="svp", OMP_NUM_THREADS="1"))
    path = output / ("input."+target)
    if path.is_symlink() or not 0 < path.stat().st_size <= MAX_BYTES:
        raise ValueError("fixture_author_output")
    data = path.read_bytes()
    # These are independent synthetic controls authored for format conformance,
    # not publisher documents or human evaluation labels.
    sys.stdout.write(json.dumps(dict(version="legacy-fixture-author/1", source_sha256=hashlib.sha256(source.read_bytes()).hexdigest(),
        sha256=hashlib.sha256(data).hexdigest(), extension=target, content=base64.b64encode(data).decode())))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.stderr.write("legacy_fixture_author_failed\n")
        raise SystemExit(1)
