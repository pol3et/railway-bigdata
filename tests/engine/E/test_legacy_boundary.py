"""Simulated OCI boundary conformance, not real legacy-format/LibreOffice tests."""
import base64
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import struct

import pytest

ROOT = Path(__file__).resolve().parents[3]
DOCX = ROOT / "tests/fixtures/native/synthetic.docx"


def synthetic_ole(monkeypatch):
    import olefile
    raw = bytearray(2048)
    raw[:8] = bytes.fromhex("D0CF11E0A1B11AE1")
    struct.pack_into("<HHHHH", raw, 24, 0x3e, 3, 0xfffe, 9, 6)
    struct.pack_into("<I", raw, 44, 1)
    class Ole:
        def __init__(self, stream, **kwargs):
            assert stream.read() == raw
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def listdir(self, **kwargs): return [["WordDocument"]]
        def openstream(self, name): return BytesIO(b"\x00" * 32)
    monkeypatch.setattr(olefile, "OleFileIO", Ole)
    return bytes(raw)


def reply(raw):
    converted = DOCX.read_bytes()
    return dict(version="legacy-conversion/1", original_sha256=sha256(raw).hexdigest(),
        converted_sha256=sha256(converted).hexdigest(), converted_media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        converter_version="LibreOffice synthetic-test/1", mode="native", native_failure=None,
        content=base64.b64encode(converted).decode())


def test_one_input_read_only_no_network_credentials_or_daemon(monkeypatch, tmp_path):
    from railway_engine.documents.legacy.boundary import LegacyConverter
    raw = synthetic_ole(monkeypatch)
    monkeypatch.setenv("EXAMPLE_PRIVATE_KEY", "synthetic-secret-must-not-propagate")
    calls = []
    def invoke(command, *, timeout, limit, env):
        calls.append(command)
        assert command[:2] == ["docker", "run"]
        assert "--network=none" in command and "--read-only" in command
        assert "--memory=512m" in command and "--memory-swap=512m" in command
        assert "--cap-drop=ALL" in command and "--security-opt=no-new-privileges" in command
        assert "--user=65532:65532" in command and "--pull=never" in command
        assert "--cpus=1" in command and "--pids-limit=64" in command
        mount = command[command.index("--mount") + 1]
        assert mount.endswith(",target=/input,readonly")
        assert "docker.sock" not in mount and "config.json" not in mount
        assert "EXAMPLE_PRIVATE_KEY" not in env
        assert timeout <= 60 and limit < 50*1024*1024
        return json.dumps(reply(raw)).encode()
    result = LegacyConverter("sha256:"+"a"*64, output_root=tmp_path, invoke=invoke).convert(raw, "application/msword")
    assert result.converted == DOCX.read_bytes()
    assert result.receipt["original_sha256"] == sha256(raw).hexdigest()
    assert result.receipt["effective_strength"] == "text_layer_unchecked"
    assert result.receipt["numeric_eligibility"] == "unqualified"
    assert len(calls) == 1 and list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("key,value", [("original_sha256","b"*64), ("converted_sha256","b"*64),
    ("mode","pdf_fallback"), ("converter_version",""), ("native_failure","invented")])
def test_converter_reply_cannot_change_bound_inputs_or_claim_a_false_mode(monkeypatch, tmp_path, key, value):
    from railway_engine.documents.legacy.boundary import LegacyConverter
    raw = synthetic_ole(monkeypatch)
    response = reply(raw)
    response[key] = value
    with pytest.raises(ValueError, match="legacy_response_invalid"):
        LegacyConverter("sha256:"+"a"*64, output_root=tmp_path,
            invoke=lambda *args, **kwargs:json.dumps(response).encode()).convert(raw, "application/msword")
    assert list(tmp_path.iterdir()) == []


def test_unpinned_image_and_wrong_file_never_launch_conversion(tmp_path):
    from railway_engine.documents.legacy.boundary import LegacyConverter
    with pytest.raises(ValueError, match="legacy_image_must_be_pinned"):
        LegacyConverter("libreoffice:latest", output_root=tmp_path)
    def denied(*args, **kwargs):
        pytest.fail("unadmitted input reached converter")
    converter = LegacyConverter("sha256:"+"a"*64, output_root=tmp_path, invoke=denied)
    with pytest.raises(ValueError, match="legacy_ole_signature"):
        converter.convert(DOCX.read_bytes(), "application/msword")
    with pytest.raises(ValueError, match="legacy_media_unsupported"):
        converter.convert(b"arbitrary", "application/octet-stream")


@pytest.mark.parametrize("daemon_available", [True, False])
def test_container_cleanup_must_be_confirmed_even_if_cli_already_exited(monkeypatch, daemon_available):
    import railway_engine.documents.legacy.boundary as boundary
    import subprocess
    class Process:
        returncode = 0
        stdout = BytesIO(b"bounded response")
        def poll(self): return 0
        def wait(self, **kwargs): return 0
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs:Process())
    commands = []
    def cleanup(command, **kwargs):
        commands.append(command)
        return subprocess.CompletedProcess(command, 0 if daemon_available and "ls" in command else 1, stdout=b"")
    monkeypatch.setattr(subprocess, "run", cleanup)
    command = ["docker", "run", "--name", "rail-legacy-"+"a"*32]
    if daemon_available:
        assert boundary.run_isolated(command, timeout=10, limit=100, env={}) == b"bounded response"
    else:
        with pytest.raises(ValueError, match="legacy_cleanup_unconfirmed"):
            boundary.run_isolated(command, timeout=10, limit=100, env={})
    assert all("rail-legacy-"+"a"*32 in " ".join(c) for c in commands)


def test_typed_worker_failure_survives_without_copying_diagnostics(monkeypatch):
    import railway_engine.documents.legacy.boundary as boundary
    import subprocess
    class Process:
        returncode = 1
        stdout = BytesIO(b'{"version":"legacy-error/1","code":"legacy_isolation_unqualified"}')
        def poll(self): return 1
        def wait(self, **kwargs): return 1
    monkeypatch.setattr(subprocess, "Popen", lambda *args, **kwargs:Process())
    monkeypatch.setattr(subprocess, "run", lambda command, **kwargs:subprocess.CompletedProcess(command, 0))
    with pytest.raises(ValueError, match="^legacy_isolation_unqualified$"):
        boundary.run_isolated(["docker", "run", "--name", "rail-legacy-"+"a"*32], timeout=10, limit=1000, env={})
