"""Bounded, test-only OCR prerequisite; never delete caller-managed containers."""

from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import uuid

from infra.containers.environment import lock, validate_lane


class OCRUnavailable(RuntimeError):
    """A prerequisite was not available; pytest must report the scan as skipped."""


def command(argv, env, timeout=30):
    return subprocess.run(argv, env=env, capture_output=True, text=True,
                          check=True, timeout=timeout).stdout.strip()


def verify_container(name, env):
    version = command(["docker", "exec", name, "tesseract", "--version"], env)
    languages = command(["docker", "exec", name, "tesseract", "--list-langs"], env)
    if (version.splitlines()[:1] != ["tesseract 5.3.0"]
            or not {"hun", "deu", "eng"} <= set(languages.splitlines())):
        raise RuntimeError("OCR helper must provide Tesseract 5.3.0 and hun/deu/eng")


@contextmanager
def ocr_container(environ):
    env = dict(environ)
    external = env.get("RAIL_TEST_OCR_CONTAINER")
    if external:
        # Caller owns startup and cleanup; a broken explicit helper is an error.
        verify_container(external, env)
        yield external
        return
    project = env.get("COMPOSE_PROJECT_NAME") or "rail-test-q-" + uuid.uuid4().hex[:12]
    validate_lane(project)
    if project == "b-demo":
        raise ValueError("protected demo project")
    env["COMPOSE_PROJECT_NAME"] = project
    image = env.setdefault("RAIL_TEST_OCR_IMAGE", "railway-test-ocr:tesseract-5.3.0")
    compose = ["docker", "compose", "--env-file", os.devnull, "-f",
               str(Path(__file__).with_name("compose.ocr.yaml")), "-p", project]
    with lock("project-" + project):
        try:
            command(["docker", "info", "--format", "{{.ServerVersion}}"], env)
        except (OSError, subprocess.SubprocessError) as exc:
            raise OCRUnavailable("OCR NOT RUN: Docker daemon/CLI unavailable") from exc
        existing = command(["docker", "ps", "-aq", "--filter",
                            "label=com.docker.compose.project=" + project,
                            "--filter", "label=com.docker.compose.service=ocr"], env)
        if existing:
            raise RuntimeError("existing OCR helper in project; refuse to replace or remove it")
        try:
            command(["docker", "image", "inspect", image, "--format", "{{.Id}}"], env)
        except subprocess.CalledProcessError:
            try:
                command([*compose, "build", "ocr"], env, timeout=180)
            except (OSError, subprocess.SubprocessError) as exc:
                raise OCRUnavailable("OCR NOT RUN: local OCR image absent and build failed or exceeded 180s") from exc
        name = project + "-ocr-1"
        try:
            command([*compose, "up", "--no-build", "--pull", "never", "--wait",
                     "--wait-timeout", "30", "ocr"], env, timeout=45)
            verify_container(name, env)
            print("OCR RUN: owned helper " + name, flush=True)
            yield name
        finally:
            # Service-only rm: never down a project that may have other services.
            # Startup errors are failures, and partial startup must be removed too.
            command([*compose, "rm", "-f", "-s", "-v", "ocr"], env)
