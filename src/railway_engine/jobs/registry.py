"""Component-owned manifests; this package never registers a component's handlers."""

import json
import re
from importlib import import_module
from pathlib import Path
from string import Formatter

from jsonschema import Draft202012Validator

PRIORITIES = {
    "interactive": 100,
    "admin": 80,
    "scheduled": 50,
    "eval": 30,
    "learning": 20,
    "backfill": 10,
}
FIELDS = frozenset(
    [
        "processor_key",
        "owner_role",
        "lane",
        "queue_key",
        "priority_class",
        "max_attempts",
        "retryable_errors",
        "backoff",
        "timeout_s",
        "heartbeat_s",
        "idempotency_template",
        "payload_schema",
        "result_schema",
        "cost_class",
        "model_role_label",
        "concurrency_cap",
        "network",
        "event_fields",
        "continuations",
        "handler",
        "test_ref",
    ]
)


def validate_manifest(manifest):
    if set(manifest) != FIELDS:
        raise ValueError(f"manifest fields differ: {sorted(set(manifest) ^ FIELDS)}")
    if not re.fullmatch(r"[a-zA-Z][\w.]*@[1-9]\d*", manifest["processor_key"]):
        raise ValueError("processor key must include a positive version")
    if (
        manifest["lane"] not in {"net", "cpu", "doc", "embed", "model"}
        or manifest["priority_class"] not in PRIORITIES
    ):
        raise ValueError("unknown lane or priority")
    if (
        not manifest["queue_key"]
        or manifest["cost_class"] not in {"none", "model"}
        or manifest["network"] not in {"none", "egress"}
    ):
        raise ValueError("invalid queue, cost or network policy")
    if manifest["cost_class"] == "model" and (
        manifest["lane"] != "model" or not manifest["model_role_label"]
    ):
        raise ValueError("model jobs require model lane and role")
    if manifest["queue_key"] == "flow":
        raise ValueError("flow queue is reserved for aggregate roots")
    if manifest["cost_class"] == "model":
        fields = {
            field
            for _, field, _, _ in Formatter().parse(manifest["idempotency_template"])
            if field
        }
        if not {"role_label", "prompt_version", "model_id", "input_digest"} <= fields:
            raise ValueError(
                "model identity requires role, prompt, model and input digest"
            )
    if (
        not (0 < manifest["heartbeat_s"] < manifest["timeout_s"])
        or manifest["max_attempts"] < 1
    ):
        raise ValueError("invalid heartbeat, timeout or attempts")
    if set(manifest["backoff"]) != {"base_s", "cap_s"} or not (
        0 <= manifest["backoff"]["base_s"] <= manifest["backoff"]["cap_s"]
    ):
        raise ValueError("invalid backoff")
    if manifest["concurrency_cap"] is not None and manifest["concurrency_cap"] < 1:
        raise ValueError("invalid concurrency cap")
    for name in ("payload_schema", "result_schema"):
        schema = manifest[name]
        Draft202012Validator.check_schema(schema)
        if (
            schema.get("type") != "object"
            or schema.get("additionalProperties") is not False
        ):
            raise ValueError("payload and result must be closed objects")
    if not set(manifest["event_fields"]) <= set(
        manifest["result_schema"].get("properties", {})
    ):
        raise ValueError("event fields must be declared result metadata")
    if not re.fullmatch(r"[\w.]+:[\w]+", manifest["handler"]):
        raise ValueError("handler must be module:function")
    refs = manifest["test_ref"]
    if (
        not isinstance(refs, dict)
        or set(refs) != {"duplicate", "killed"}
        or not all(isinstance(x, str) and "::" in x for x in refs.values())
    ):
        raise ValueError(
            "both duplicate-effect and killed-publication test refs are required"
        )
    return manifest


def handler_for(manifest):
    module, name = manifest["handler"].split(":")
    return getattr(import_module(module), name)


def load_manifests(jobs, paths):
    """Explicit component paths; no recursive discovery or copied handler registry."""
    count = 0
    for path in paths:
        data = json.loads(Path(path).read_text())
        for manifest in data if isinstance(data, list) else [data]:
            jobs.register(manifest)
            count += 1
    return count


def run_conformance(manifests, *, root):
    """Run each owner's duplicate/kill references, without a shell or path escape."""
    import subprocess
    import sys

    root = Path(root).resolve()
    refs = []
    for manifest in manifests:
        for value in manifest["test_ref"].values():
            path, selector = value.split("::", 1)
            resolved = (root / path).resolve()
            if (
                not resolved.is_relative_to(root)
                or not resolved.is_file()
                or selector.startswith("-")
            ):
                raise ValueError(
                    "conformance reference must resolve inside the repository"
                )
            refs.append(str(resolved) + "::" + selector)
    if not refs:
        raise ValueError("no conformance tests")
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *dict.fromkeys(refs)],
        cwd=root,
        text=True,
        capture_output=True,
        check=False,
    )
