"""Worker limits are enforced before arbitrary retained native input is read."""

import json
import subprocess

import pytest


def test_native_worker_refuses_host_without_linux_limits(monkeypatch, tmp_path):
    from railway_engine.documents.native import worker

    monkeypatch.setattr(worker, "LINUX_LIMITS", False)
    with pytest.raises(worker.ReaderUnavailable, match="native_worker_requires_linux_limits"):
        worker.NativeReader(output_root=tmp_path).read(b"# Fixture", "text/markdown", 5)


def test_native_worker_uses_bounded_offline_child_and_no_secret_environment(monkeypatch, tmp_path):
    from railway_engine.documents.native import worker

    monkeypatch.setattr(worker, "LINUX_LIMITS", True)
    monkeypatch.setenv("EXAMPLE_PRIVATE_TOKEN", "synthetic-never-forward")
    calls = []
    def run(command, **options):
        calls.append((command, options))
        assert options["timeout"] == 7
        assert options["input"] == b"# Fixture"
        assert "EXAMPLE_PRIVATE_TOKEN" not in options["env"]
        assert options["env"]["OMP_NUM_THREADS"] == "1"
        assert options["env"]["HF_HUB_OFFLINE"] == "1"
        assert options["cwd"].is_relative_to(tmp_path)
        options["stdout"].write(json.dumps({"pipeline":"SimplePipeline", "model_calls":0}).encode())
        return subprocess.CompletedProcess(command, 0)
    monkeypatch.setattr(worker.subprocess, "run", run)
    result = worker.NativeReader(output_root=tmp_path, memory_mb=2048).read(b"# Fixture", "text/markdown", 7)
    assert result["model_calls"] == 0
    assert calls[0][0][-1] == "2048"
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize("outcome,reason", [("timeout", "native_reader_timeout"),
                                            ("error", "native_reader_failed"),
                                            ("invalid", "native_reader_invalid_output")])
def test_native_worker_sanitizes_child_failure(monkeypatch, tmp_path, outcome, reason):
    from railway_engine.documents.native import worker

    monkeypatch.setattr(worker, "LINUX_LIMITS", True)
    def run(command, **options):
        if outcome == "timeout":
            raise subprocess.TimeoutExpired(command, 1)
        options["stdout"].write(b"not JSON: untrusted document text")
        options["stderr"].write(b"untrusted document text")
        return subprocess.CompletedProcess(command, 1 if outcome == "error" else 0)
    monkeypatch.setattr(worker.subprocess, "run", run)
    with pytest.raises(worker.ReaderUnavailable, match="^" + reason + "$"):
        worker.NativeReader(output_root=tmp_path).read(b"# Fixture", "text/markdown", 1)
    assert list(tmp_path.iterdir()) == []
