"""Lifecycle regressions use a fake Docker boundary, never another lane's daemon state."""

from contextlib import nullcontext
import subprocess

import pytest

from . import ocr_support as ocr


def docker(monkeypatch, *, fail=None, existing=False):
    calls = []

    def run(argv, **kwargs):
        calls.append(argv)
        if fail and fail in argv:
            raise subprocess.CalledProcessError(1, argv)
        output = ""
        if "ps" in argv:
            output = "existing-id" if existing else ""
        if "--version" in argv:
            output = "tesseract 5.3.0\n"
        if "--list-langs" in argv:
            output = "eng\ndeu\nhun\n"
        return subprocess.CompletedProcess(argv, 0, output, "")

    monkeypatch.setattr(ocr.subprocess, "run", run)
    monkeypatch.setattr(ocr, "lock", lambda *a, **k: nullcontext())
    return calls


@pytest.mark.parametrize("failure", [None, AssertionError, KeyboardInterrupt])
def test_owned_helper_is_removed_after_test(monkeypatch, failure):
    calls = docker(monkeypatch)
    try:
        with ocr.ocr_container({"COMPOSE_PROJECT_NAME": "b-doc-checks"}) as name:
            assert name == "b-doc-checks-ocr-1"
            if failure:
                raise failure()
    except BaseException as exc:
        assert failure and isinstance(exc, failure)
    assert any("up" in c for c in calls)
    assert "rm" in calls[-1] and calls[-1][-1] == "ocr"
    assert "-f" in calls[-1] and "-s" in calls[-1]
    assert all("down" not in c for c in calls)


def test_external_helper_is_checked_but_never_removed(monkeypatch):
    calls = docker(monkeypatch)
    with ocr.ocr_container({"RAIL_TEST_OCR_CONTAINER": "release-owned-ocr"}) as name:
        assert name == "release-owned-ocr"
    assert all("compose" not in c for c in calls)


@pytest.mark.parametrize("failed_command", ["info", "build"])
def test_missing_prerequisite_is_not_run(monkeypatch, failed_command):
    calls = docker(monkeypatch, fail=failed_command)
    if failed_command == "build":
        original = ocr.subprocess.run

        def missing_image(argv, **kwargs):
            if "image" in argv:
                raise subprocess.CalledProcessError(1, argv)
            return original(argv, **kwargs)

        monkeypatch.setattr(ocr.subprocess, "run", missing_image)
    with pytest.raises(ocr.OCRUnavailable, match="OCR NOT RUN"):
        with ocr.ocr_container({}):
            pytest.fail("Unavailable prerequisite must not run a scan")
    assert all("up" not in c for c in calls)


def test_existing_project_helper_is_never_touched(monkeypatch):
    calls = docker(monkeypatch, existing=True)
    with pytest.raises(RuntimeError, match="existing"):
        with ocr.ocr_container({"COMPOSE_PROJECT_NAME": "b-doc-checks"}):
            pass
    assert all("up" not in c and "rm" not in c for c in calls)


def test_partial_start_is_cleaned_and_stays_failure(monkeypatch):
    calls = docker(monkeypatch, fail="up")
    with pytest.raises(subprocess.CalledProcessError):
        with ocr.ocr_container({"COMPOSE_PROJECT_NAME": "b-doc-checks"}):
            pass
    assert "rm" in calls[-1]


@pytest.mark.parametrize("reason", [subprocess.TimeoutExpired(["docker"], 45), KeyboardInterrupt()])
def test_interrupted_start_is_cleaned(monkeypatch, reason):
    calls = docker(monkeypatch)
    original = ocr.subprocess.run

    def interrupted(argv, **kwargs):
        if "up" in argv:
            raise reason
        return original(argv, **kwargs)

    monkeypatch.setattr(ocr.subprocess, "run", interrupted)
    with pytest.raises(type(reason)):
        with ocr.ocr_container({"COMPOSE_PROJECT_NAME": "b-doc-checks"}):
            pass
    assert "rm" in calls[-1]


@pytest.mark.parametrize("version,languages", [
    ("tesseract 4.0.0", "eng\ndeu\nhun"),
    ("tesseract 5.3.0", "eng\ndeu"),
])
def test_wrong_engine_or_languages_are_failures(monkeypatch, version, languages):
    calls = docker(monkeypatch)
    original = ocr.subprocess.run

    def wrong_engine(argv, **kwargs):
        if "--version" in argv or "--list-langs" in argv:
            output = version if "--version" in argv else languages
            return subprocess.CompletedProcess(argv, 0, output, "")
        return original(argv, **kwargs)

    monkeypatch.setattr(ocr.subprocess, "run", wrong_engine)
    with pytest.raises(RuntimeError, match="Tesseract 5.3.0"):
        with ocr.ocr_container({"COMPOSE_PROJECT_NAME": "b-doc-checks"}):
            pass
    assert "rm" in calls[-1]


def test_cleanup_failure_cannot_pass(monkeypatch):
    docker(monkeypatch, fail="rm")
    with pytest.raises(subprocess.CalledProcessError):
        with ocr.ocr_container({"COMPOSE_PROJECT_NAME": "b-doc-checks"}):
            pass


@pytest.mark.parametrize("project", ["b-demo", "rail-shared", "eng-int", "../bad"])
def test_protected_or_invalid_project_stops_before_docker(monkeypatch, project):
    calls = docker(monkeypatch)
    with pytest.raises(ValueError):
        with ocr.ocr_container({"COMPOSE_PROJECT_NAME": project}):
            pass
    assert calls == []
