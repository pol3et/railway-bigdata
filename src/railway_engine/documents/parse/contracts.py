"""Consume C's schemas directly; never maintain a second wire schema."""

import json
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[4] / "contracts"


@lru_cache(maxsize=1)
def registry():
    result = Registry()
    for directory in ("schema", "jobs"):
        for path in sorted((ROOT / directory).glob("*.json")):
            schema = json.loads(path.read_text())
            if "$id" in schema:
                result = result.with_resource(
                    schema["$id"], Resource.from_contents(schema)
                )
    return result


def schema(name, definition=None, *, directory="schema"):
    value = json.loads((ROOT / directory / f"{name}.schema.json").read_text())
    return {"$ref": value["$id"] + (f"#/$defs/{definition}" if definition else "")}


def validate(name, value, definition=None):
    validator = Draft202012Validator(
        schema(name, definition), registry=registry(), format_checker=FormatChecker()
    )
    error = next(validator.iter_errors(value), None)
    if error:
        # Do not copy untrusted source text into logs or job errors.
        raise ValueError(f"{name} contract violation at {list(error.absolute_path)}")
    return value


def inline_schema(ref):
    """J requires closed inline schemas; resolve C refs without editing them."""
    if isinstance(ref, list):
        return [inline_schema(x) for x in ref]
    if not isinstance(ref, dict):
        return ref
    if "$ref" in ref:
        return inline_schema(registry().resolver().lookup(ref["$ref"]).contents)
    return {
        key: inline_schema(value)
        for key, value in ref.items()
        if key not in ("$defs", "$id", "$schema")
    }
