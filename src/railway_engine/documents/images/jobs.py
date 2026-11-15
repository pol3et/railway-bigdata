"""D's processor manifest and adapter to the integrated J registry."""

import json
import os
from copy import deepcopy
from pathlib import Path

import psycopg

from railway_engine.storage import Storage

from .render import PageImages


def _resolve(uri, contracts_root):
    """Resolve only C's local schemas, without network or copied schema files."""
    prefix = "https://railway.invalid/contracts/"
    target, _, fragment = uri.partition("#")
    if not target.startswith(prefix):
        raise ValueError("Only canonical local contract references are allowed")
    path = (contracts_root / target[len(prefix) :]).resolve()
    if not path.is_relative_to(contracts_root.resolve()):
        raise ValueError("Contract path escapes its root")
    value = json.loads(path.read_text())
    for segment in fragment.lstrip("/").split("/") if fragment else []:
        value = value[segment.replace("~1", "/").replace("~0", "~")]

    def expand(node):
        if isinstance(node, list):
            return [expand(x) for x in node]
        if isinstance(node, dict):
            if "$ref" in node:
                return _resolve(node["$ref"], contracts_root) | {
                    k: expand(v) for k, v in node.items() if k != "$ref"
                }
            return {k: expand(v) for k, v in node.items()}
        return node

    return expand(value)


def register_processor(jobs, *, contracts_root=None):
    """Translate J's pre-freeze registry encodings at this component boundary.

    processors.json remains C-conformant (URI schemas, named backoff and test
    fields). J currently consumes inline schemas, base_s/cap_s and duplicate/
    killed. No provider files or schemas are altered. Container composition
    must supply the mounted canonical contracts root when outside the checkout.
    """
    manifest = json.loads(Path(__file__).with_name("processors.json").read_text())
    root = (
        Path(contracts_root)
        if contracts_root
        else Path(__file__).resolve().parents[4] / "contracts"
    )
    adapted = deepcopy(manifest)
    for name in ("payload_schema", "result_schema"):
        adapted[name] = _resolve(manifest[name], root)
    adapted["backoff"] = {
        "base_s": manifest["backoff"]["initial_s"],
        "cap_s": manifest["backoff"]["maximum_s"],
    }
    adapted["test_ref"] = {
        "duplicate": manifest["test_ref"]["duplicate_effect"],
        "killed": manifest["test_ref"]["killed_at_publication"],
    }
    jobs.register(adapted)


def configured_storage(ctx):
    connection = psycopg.connect(os.environ["RAIL_DATABASE_URL"], autocommit=True)
    try:
        return Storage(os.environ["RAIL_RAW_ROOT"], connection)
    except BaseException:
        connection.close()
        raise


def page_images(ctx, payload):
    store = configured_storage(ctx)
    try:
        actor = {
            "workspace_id": str(ctx.request.workspace_id),
            "user_id": str(ctx.request.user_id) if ctx.request.user_id else None,
        }
        service = PageImages(store, actor_context=actor, run_id=ctx.claim.run["id"])
        result = service(payload)
        return ctx.publish(result)
    finally:
        store.db.close()
