"""Validate against C's canonical schemas; no competing wire definitions."""

import json
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource


@lru_cache(maxsize=1)
def _schemas():
    # P mounts the canonical repository contracts beside src in its runtime stack.
    root = Path(__file__).resolve().parents[3] / "contracts"
    schemas = [
        json.loads(path.read_text())
        for group in ("schema", "tools")
        for path in (root / group).glob("*.schema.json")
    ]
    return {s["$id"]: s for s in schemas}, Registry().with_resources(
        (s["$id"], Resource.from_contents(s)) for s in schemas
    )


@lru_cache(maxsize=16)
def validator(name):
    _schemas_by_id, registry = _schemas()
    uri = "https://railway.invalid/contracts/" + name
    return Draft202012Validator(
        {"$ref": uri}, registry=registry, format_checker=FormatChecker()
    )
