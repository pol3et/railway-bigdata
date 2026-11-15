"""Canonical primitive patches over spec content, with reversible item changes."""

import json
from copy import deepcopy
from hashlib import sha256

from jsonschema import ValidationError

from railway_engine.calculations import CalculationError
from railway_engine.calculations.contracts import validator


def validate(name, value):
    try:
        validator(name).validate(value)
    except ValidationError as exc:
        raise CalculationError(
            "INVALID_ARGUMENT",
            "Input does not match the frozen contract.",
            field=".".join(map(str, exc.absolute_path)) or None,
        ) from exc


def digest(value):
    return sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode()
    ).hexdigest()


def content(spec):
    return {
        k: deepcopy(v)
        for k, v in spec.items()
        if k not in ("version", "parent_version", "provenance")
    }


def spec_hash(spec):
    """Hash semantic content, excluding self-referential/volatile provenance."""
    return digest(content(spec))


def _escape(value):
    return str(value).replace("~", "~0").replace("/", "~1")


def _parts(path):
    if not path.startswith("/") or path == "/":
        raise CalculationError(
            "INVALID_ARGUMENT", "Patch requires a non-root JSON pointer."
        )
    return [s.replace("~1", "/").replace("~0", "~") for s in path[1:].split("/")]


def apply_patches(spec, patches):
    """Apply validated persisted primitives; this is not an arbitrary-edit endpoint.

    Adding a source's scalar leaves materializes its missing object/list parents.
    Paths otherwise follow JSON Pointer and array add/remove semantics.
    """
    result = deepcopy(spec)
    for patch in patches:
        validate("schema/widget.schema.json#/$defs/PrimitivePatch", patch)
        parts = _parts(patch["path"])
        if parts[0] in (
            "version",
            "parent_version",
            "provenance",
            "id",
            "schema_version",
        ):
            raise CalculationError(
                "INVALID_ARGUMENT", "Identity and provenance are server-owned."
            )
        target = result
        try:
            for i, key in enumerate(parts[:-1]):
                new = [] if parts[i + 1].isdigit() else {}
                if isinstance(target, list):
                    index = int(key)
                    if index == len(target) and patch["op"] == "add":
                        target.append(new)
                    target = target[index]
                else:
                    if key not in target and patch["op"] == "add":
                        target[key] = new
                    target = target[key]
            key = int(parts[-1]) if isinstance(target, list) else parts[-1]
            if patch["op"] == "remove":
                del target[key]
            elif patch["op"] == "add" and isinstance(target, list):
                if not 0 <= key <= len(target):
                    raise IndexError(key)
                target.insert(key, deepcopy(patch["value"]))
            else:
                if patch["op"] == "replace" and (
                    key not in target
                    if isinstance(target, dict)
                    else not 0 <= key < len(target)
                ):
                    raise KeyError(key)
                target[key] = deepcopy(patch["value"])
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise CalculationError(
                "INVALID_ARGUMENT", "Patch path is not available.", field=patch["path"]
            ) from exc
    return result


def diff(before, after):
    """Changes to supported item arrays are whole items; other objects use leaves."""
    patches = []
    typed = {"steps", "params", "controls", "annotations"}

    def emit(op, path, value=None, item_id="widget"):
        p = {"op": op, "item_id": item_id, "path": path}
        if op != "remove":
            p["value"] = deepcopy(value)
        validate("schema/widget.schema.json#/$defs/PrimitivePatch", p)
        patches.append(p)

    def walk(a, b, path, item):
        if a == b:
            return
        if isinstance(a, dict) and isinstance(b, dict):
            for k in sorted(a.keys() - b.keys()):
                emit("remove", path + "/" + _escape(k), item_id=item)
            for k in sorted(b):
                child = path + "/" + _escape(k)
                if k not in a:
                    add(b[k], child, item)
                else:
                    walk(a[k], b[k], child, item)
        elif (
            isinstance(a, list)
            and isinstance(b, list)
            and (any(isinstance(v, dict) for v in a + b))
        ):
            for i in range(len(a) - 1, len(b) - 1, -1):
                emit("remove", path + "/" + str(i), item_id=a[i].get("id", item))
            for i, value in enumerate(b):
                child, ident = path + "/" + str(i), value.get("id", item)
                if path.strip("/") in typed:
                    if i >= len(a):
                        emit("add", child, value, ident)
                    elif a[i] != value:
                        emit("replace", child, value, ident)
                elif i >= len(a):
                    add(value, child, ident)
                else:
                    walk(a[i], value, child, ident)
        else:
            emit("replace", path, b, item)

    def add(value, path, item):
        if isinstance(value, dict):
            for k, v in sorted(value.items()):
                add(v, path + "/" + _escape(k), item)
        elif isinstance(value, list) and any(isinstance(v, dict) for v in value):
            for i, v in enumerate(value):
                add(v, path + "/" + str(i), item)
        else:
            emit("add", path, value, item)

    walk(content(before), content(after), "", "widget")
    if len(patches) > 100:
        raise CalculationError(
            "INVALID_ARGUMENT", "Edit exceeds the bounded patch count."
        )
    return patches


def item_changes(before, after):
    def items(spec):
        found = {
            "view": spec["view"],
            "title": spec["title"],
            "sources": spec["sources"],
        }
        for group in ("steps", "params", "controls", "annotations"):
            found.update({v["id"]: v for v in spec[group]})
        return found

    left, right = items(before), items(after)
    return [
        {
            "item_id": k,
            "before_hash": digest(left[k]) if k in left else None,
            "after_hash": digest(right[k]) if k in right else None,
        }
        for k in sorted(left.keys() | right.keys())
        if left.get(k) != right.get(k)
    ]
