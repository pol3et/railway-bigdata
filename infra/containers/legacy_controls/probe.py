"""Test-image-only probes. Marker writes stay in disposable /work tmpfs."""
import errno
import json
from pathlib import Path
import resource
import socket
import subprocess
import sys
import time

from in_container import check_isolation, fresh_profile, MAX_BYTES


def main():
    check_isolation()
    resource.setrlimit(resource.RLIMIT_CPU,(45,45))
    resource.setrlimit(resource.RLIMIT_FSIZE,(MAX_BYTES,MAX_BYTES))
    resource.setrlimit(resource.RLIMIT_NOFILE,(128,128))
    mode=sys.argv[1] if len(sys.argv)==2 else ""
    if mode=="limits":
        def blocked(path):
            try:
                with path.open("ab") as stream:
                    stream.write(b"owned-test")
            except OSError as exc:
                return exc.errno in {errno.EROFS,errno.EACCES}
            return False
        network=False
        try:
            with socket.create_connection(("192.0.2.1",9),timeout=1):
                pass
        except OSError:
            network=True
        limited=False
        try:
            with Path("/work/file-limit").open("wb") as stream:
                for i in range(33):
                    stream.write(b"x"*(1024*1024))
        except OSError as exc:
            limited=exc.errno==errno.EFBIG and Path("/work/file-limit").stat().st_size<=MAX_BYTES
        print(json.dumps(dict(version="legacy-probe/1",network_blocked=network,
            input_write_blocked=blocked(Path("/input/input.bin")),
            root_write_blocked=blocked(Path("/opt/rail-legacy/probe-marker")),file_limit_observed=limited)))
    elif mode=="timeout":
        time.sleep(120)  # Parent must kill and confirm cleanup after two seconds.
    elif mode=="output":
        sys.stdout.write("x"*16384)  # Parent's explicit test cap is 1024 bytes.
    elif mode in {"macro-positive","macro-blocked"}:
        profile=fresh_profile(Path("/work/profile"))
        from macro_fixture import write_profile_control
        write_profile_control(profile)
        if mode=="macro-positive":
            path=profile/"user/registrymodifications.xcu"
            text=path.read_text().replace("<value>true</value>","<value>false</value>").replace("<value>3</value>","<value>0</value>")
            path.write_text(text)
        out=Path("/work/out")
        out.mkdir()
        timed_out=False
        try:
            result=subprocess.run(["/usr/bin/libreoffice","-env:UserInstallation="+profile.as_uri(),"--headless","--nologo",
                "--nodefault","--norestore","/input/input.odt","macro:///Standard.Module1.OnOpen",
                "--convert-to","docx","--outdir",str(out)],stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,timeout=15,check=False,
                env=dict(PATH="/usr/bin:/bin",HOME="/work",LANG="C.UTF-8",SAL_USE_VCLPLUGIN="svp"))
            exit_code=result.returncode
        except subprocess.TimeoutExpired:
            # Preserve the control's observed outcome before the disposable
            # container exits/reaps any remaining LibreOffice child.
            timed_out=True
            exit_code=None
        marker=Path("/work/macro-executed").is_file()
        print(json.dumps(dict(version="legacy-probe/1",document_loaded=(out/"input.docx").is_file() or marker,
                              marker_created=marker,process_timed_out=timed_out,exit_code=exit_code,
                              control_scope="global_user_profile_basic")))
    else:
        raise ValueError("legacy_probe_mode")


if __name__=="__main__":
    try:
        main()
    except Exception:
        sys.stdout.write(json.dumps(dict(version="legacy-error/1",code="legacy_worker_failed")))
        raise SystemExit(1)
