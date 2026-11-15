"""Resolve the repository's canonical schemas; no component schema fork."""

import json
from functools import lru_cache
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[4]


@lru_cache
def registry():
    result = Registry()
    for path in (ROOT / "contracts").rglob("*.schema.json"):
        schema = json.loads(path.read_text())
        result = result.with_resource(schema["$id"], Resource.from_contents(schema))
    return result


@lru_cache
def validator(name):
    return Draft202012Validator(
        {"$ref": "https://railway.invalid/contracts/" + name},
        registry=registry(),
        format_checker=FormatChecker(),
    )


def validate(name, value):
    validator(name).validate(value)
