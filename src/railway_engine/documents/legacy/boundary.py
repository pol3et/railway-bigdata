"""Operator-side conversion boundary. Never run from a parse worker.

The normal job process must not acquire Docker privileges. This adapter launches
an already provisioned, digest-pinned image and exports bytes plus an auditable
conversion receipt. Image provisioning and policy approval remain operator tasks.
"""
import base64
from dataclasses import dataclass
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re
import struct
import subprocess
from tempfile import TemporaryDirectory
import threading
from uuid import uuid4

MAX_BYTES = 32*1024*1024
MAX_RESPONSE = 4*((MAX_BYTES+2)//3)+8192
OLE = bytes.fromhex("D0CF11E0A1B11AE1")
FORMATS = {
    "application/msword": ("doc", "docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document", {"worddocument"}),
    "application/vnd.ms-excel": ("xls", "xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", {"workbook", "book"}),
    "application/vnd.ms-powerpoint": ("ppt", "pptx", "application/vnd.openxmlformats-officedocument.presentationml.presentation", {"powerpoint document"}),
}
POLICY = dict(version="legacy-isolation/1", network="none", memory_mib=512, cpus=1, pids=64,
              wall_seconds=60, file_bytes=MAX_BYTES, macro_execution="disabled", input="read_only")
WORKER_ERRORS = {"legacy_isolation_unqualified", "legacy_worker_timeout", "legacy_native_conversion_failed",
                 "legacy_native_and_fallback_failed", "legacy_version_unavailable", "legacy_worker_failed"}


def sha(data):
    return hashlib.sha256(data).hexdigest()


def classify(data, mime):
    if mime not in FORMATS:
        raise ValueError("legacy_media_unsupported")
    if not isinstance(data, bytes) or not 512 <= len(data) <= MAX_BYTES or data[:8] != OLE:
        raise ValueError("legacy_ole_signature")
    if (struct.unpack_from("<H", data, 28)[0] != 0xfffe
            or struct.unpack_from("<H", data, 30)[0] not in {9, 12}
            or struct.unpack_from("<I", data, 44)[0] > len(data)//512
            or struct.unpack_from("<I", data, 72)[0] > len(data)//512):
        raise ValueError("legacy_ole_header")
    import olefile
    try:
        with olefile.OleFileIO(BytesIO(data), raise_defects=olefile.DEFECT_INCORRECT) as document:
            entries = document.listdir(streams=True, storages=True)
            if len(entries) > 2048:
                raise ValueError
            names = {part.casefold() for entry in entries for part in entry}
            if names & {"encryptedpackage", "encryptioninfo", "vba", "macros", "_vba_project", "_vba_project_cur"}:
                raise ValueError
            streams = {entry[0].casefold() for entry in entries if len(entry) == 1}
            if not streams & FORMATS[mime][3] or sum(bool(streams & f[3]) for f in FORMATS.values()) != 1:
                raise ValueError
            if mime == "application/msword":
                fib = document.openstream("WordDocument").read(32)
                if len(fib) < 12 or struct.unpack_from("<H", fib, 10)[0] & 0x8100:
                    raise ValueError
            elif mime == "application/vnd.ms-excel":
                from .binary_admission import check_workbook
                check_workbook(document.openstream("Workbook" if "workbook" in streams else "Book").read(MAX_BYTES+1))
            else:
                from .binary_admission import check_presentation
                if "current user" not in streams:
                    raise ValueError
                check_presentation(document.openstream("Current User").read(4097),
                                   document.openstream("PowerPoint Document").read(MAX_BYTES+1))
    except Exception:
        raise ValueError("legacy_ole_type_or_safety") from None
    return FORMATS[mime]


def minimal_environment():
    return {key:os.environ[key] for key in ("PATH", "SystemRoot", "WINDIR") if key in os.environ}


def isolated_command(image, directory, extension, name, *, allow_pdf=False):
    if "," in str(directory):
        raise ValueError("legacy_mount_path_unsupported")
    return ["docker", "run", "--rm", "--pull=never", "--name", name,
        "--network=none", "--read-only", "--user=65532:65532", "--cap-drop=ALL",
        "--security-opt=no-new-privileges", "--memory=512m", "--memory-swap=512m", "--cpus=1",
        "--pids-limit=64", "--ulimit", "nofile=128:128", "--ulimit", "cpu=45:45",
        "--ulimit", f"fsize={MAX_BYTES}:{MAX_BYTES}",
        "--tmpfs", "/work:rw,noexec,nosuid,nodev,size=134217728,mode=1777",
        "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,size=67108864,mode=1777",
        "--env", "HOME=/work", "--env", "LANG=C.UTF-8", "--env", "OMP_NUM_THREADS=1",
        "--mount", f"type=bind,source={directory},target=/input,readonly",
        image, extension, *( ["--allow-pdf"] if allow_pdf else [])]


def run_isolated(command, *, timeout, limit, env):
    name = command[command.index("--name")+1]
    if not re.fullmatch(r"rail-legacy-[0-9a-f]{32}", name):
        raise ValueError("legacy_container_identity")
    expired = threading.Event()
    process = None
    timer = None
    try:
        process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
        def stop_client():
            expired.set()
            try:
                process.kill()
            except ProcessLookupError:
                pass
        timer = threading.Timer(timeout, stop_client)
        timer.daemon = True
        timer.start()
        data = process.stdout.read(limit+1)
        if len(data) > limit:
            raise ValueError("legacy_response_limit")
        process.wait(timeout=5)
        if expired.is_set():
            raise ValueError("legacy_conversion_timeout")
        if process.returncode:
            try:
                failure = json.loads(data)
            except (ValueError, TypeError):
                failure = {}
            if (set(failure) == {"version", "code"} and failure["version"] == "legacy-error/1"
                    and failure["code"] in WORKER_ERRORS):
                raise ValueError(failure["code"])
            raise ValueError("legacy_conversion_failed")
        return data
    except (OSError, subprocess.TimeoutExpired):
        raise ValueError("legacy_conversion_failed") from None
    finally:
        if timer:
            timer.cancel()
        if process:
            if process.poll() is None:
                process.kill()
            process.wait()
            process.stdout.close()
        # A killed CLI may leave its container running. Always reap only this
        # unique conversion, even when --rm already removed it normally.
        removed = False
        try:
            result = subprocess.run(["docker", "rm", "--force", name], stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, env=env, timeout=10, check=False)
            removed = result.returncode == 0
            if not removed:
                result = subprocess.run(["docker", "container", "ls", "--all", "--filter",
                    f"name=^/{name}$", "--format", "{{.ID}}"], stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL, env=env, timeout=10, check=False)
                removed = result.returncode == 0 and result.stdout.strip() == b""
        except (OSError, subprocess.TimeoutExpired):
            pass
        if not removed:
            raise ValueError("legacy_cleanup_unconfirmed")


@dataclass(frozen=True)
class Conversion:
    converted: bytes
    receipt: dict


class LegacyConverter:
    def __init__(self, image, *, output_root="output/runtime/legacy", invoke=run_isolated):
        if not re.fullmatch(r"(?:[a-zA-Z0-9./:_-]+@)?sha256:[0-9a-f]{64}", image):
            raise ValueError("legacy_image_must_be_pinned")
        self.image, self.output_root, self.invoke = image, Path(output_root).resolve(), invoke

    def convert(self, data, mime, *, allow_pdf=False):
        extension, target, target_mime, _ = classify(data, mime)
        self.output_root.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(prefix="legacy-", dir=self.output_root) as temporary:
            directory = Path(temporary).resolve()
            assert directory.is_relative_to(self.output_root)
            directory.chmod(0o755)
            source = directory / ("input." + extension)
            source.write_bytes(data)
            source.chmod(0o644)
            command = isolated_command(self.image, directory, extension, "rail-legacy-"+uuid4().hex,
                                       allow_pdf=allow_pdf)
            raw = self.invoke(command, timeout=POLICY["wall_seconds"], limit=MAX_RESPONSE, env=minimal_environment())
        try:
            if len(raw) > MAX_RESPONSE:
                raise ValueError
            result = json.loads(raw)
            if set(result) != {"version", "original_sha256", "converted_sha256", "converted_media_type",
                               "converter_version", "mode", "native_failure", "content"}:
                raise ValueError
            converted = base64.b64decode(result.pop("content"), validate=True)
            if (result["version"] != "legacy-conversion/1" or result["original_sha256"] != sha(data)
                    or result["converted_sha256"] != sha(converted) or not 0 < len(converted) <= MAX_BYTES
                    or not isinstance(result["converter_version"], str)
                    or not result["converter_version"].startswith("LibreOffice ")
                    or len(result["converter_version"]) > 200):
                raise ValueError
            if result["mode"] == "native":
                if result["native_failure"] is not None or result["converted_media_type"] != target_mime:
                    raise ValueError
                from railway_engine.documents.native.admission import admit
                admit(converted, target_mime)
            elif result["mode"] == "pdf_fallback" and allow_pdf:
                if result["native_failure"] != "native_conversion_failed" or result["converted_media_type"] != "application/pdf":
                    raise ValueError
                # Admit the declared PDF signature here; actual PDF decoding is
                # deferred to the killable PDF child before publication.
                if not converted.startswith(b"%PDF-") or b"%%EOF" not in converted[-1024:]:
                    raise ValueError
            else:
                raise ValueError
        except Exception:
            raise ValueError("legacy_response_invalid") from None
        receipt = dict(result, original_media_type=mime, image_digest=self.image, policy=dict(POLICY),
                       effective_strength="text_layer_unchecked", numeric_eligibility="unqualified")
        return Conversion(converted, receipt)
