"""Read-only lane C acceptance entry point for scripts/check-contracts (lane P)."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path, PurePosixPath
import sys

from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = ROOT / "contracts"


def read(path):
    return json.loads(path.read_text())


def normalized(path):
    value = PurePosixPath(path)
    if value.is_absolute() or ".." in value.parts or str(value) != path or "\\" in path:
        raise ValueError(f"Noncanonical ownership path: {path}")
    return value


def contains(entry, path):
    return path == entry["path"] or (entry["kind"] == "tree" and path.startswith(entry["path"] + "/"))


def check_ownership(manifest):
    entries = manifest["paths"]
    for i, entry in enumerate(entries):
        normalized(entry["path"])
        if entry["kind"] not in {"file", "tree"} or not entry["owner"]:
            raise ValueError(f"Invalid ownership entry: {entry}")
        for prior in entries[:i]:
            if contains(prior, entry["path"]) or contains(entry, prior["path"]):
                raise ValueError(f"Ownership overlap: {prior['path']} / {entry['path']}")


def owner_of(path, manifest):
    normalized(path)
    matches = [entry["owner"] for entry in manifest["paths"] if contains(entry, path)]
    if len(matches) > 1:
        raise ValueError(f"Ownership overlap: {path}")
    return matches[0] if matches else None


def walk(value):
    if isinstance(value, dict):
        yield value
        for child in value.values():
            yield from walk(child)
    elif isinstance(value, list):
        for child in value:
            yield from walk(child)


def check_schemas():
    schemas = {}
    for path in sorted(CONTRACTS.rglob("*.schema.json")):
        schema = read(path)
        Draft202012Validator.check_schema(schema)
        if schema["$id"] in schemas:
            raise ValueError(f"Duplicate schema ID: {schema['$id']}")
        schemas[schema["$id"]] = schema
        for node in walk(schema):
            if node.get("type") == "object":
                if node.get("x-map"):
                    if not isinstance(node.get("additionalProperties"), dict):
                        raise ValueError(f"Untyped map: {path}")
                elif node.get("additionalProperties") is not False:
                    raise ValueError(f"Open object: {path}")
                elif (set(node.get("required", [])) | set(node.get("x-optional", []))) != set(node.get("properties", {})):
                    raise ValueError(f"Omittable object key (use explicit null): {path}")
                elif set(node.get("required", [])) & set(node.get("x-optional", [])):
                    raise ValueError(f"Optional key also required: {path}")
    for uri, schema in schemas.items():
        for node in walk(schema):
            if "$ref" in node:
                target, _, fragment = node["$ref"].partition("#")
                if target not in schemas:
                    raise ValueError(f"Non-local/unresolved reference in {uri}: {target}")
                value = schemas[target]
                for segment in fragment.lstrip("/").split("/") if fragment else []:
                    value = value[segment.replace("~1", "/").replace("~0", "~")]
    registry = Registry().with_resources((uri, Resource.from_contents(schema)) for uri, schema in schemas.items())
    return schemas, registry


def check_examples(registry):
    valid = invalid = 0
    names = set()
    covered = set()
    for example in read(CONTRACTS / "examples/manifest.json")["examples"]:
        if example["name"] in names:
            raise ValueError(f"Duplicate example name: {example['name']}")
        names.add(example["name"])
        schema = read(CONTRACTS / example["schema"])
        validator = Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())
        errors = list(validator.iter_errors(example["instance"]))
        if bool(errors) == example["valid"]:
            raise ValueError(f"Misclassified example {example['name']}: " + "; ".join(e.message[:200] for e in errors))
        if example["valid"]:
            valid += 1
            covered.add(example["schema"])
        else:
            invalid += 1
    expected = {p.relative_to(CONTRACTS).as_posix() for p in CONTRACTS.rglob("*.schema.json")}
    if missing := expected - covered:
        raise ValueError(f"Schema without a valid example: {sorted(missing)}")
    return valid, invalid


def check_fixtures(registry):
    root = ROOT / "tests/fixtures/contracts/examples"
    manifest = read(root / "manifest.json")
    validator = Draft202012Validator(read(CONTRACTS / "schema/fixture.schema.json"), registry=registry, format_checker=FormatChecker())
    for entry in manifest["sources"]:
        path = ROOT / entry["path"]
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError(f"Changed source bytes: {entry['path']}")
    for entry in manifest["fixtures"]:
        path = root / entry["path"]
        if hashlib.sha256(path.read_bytes()).hexdigest() != entry["sha256"]:
            raise ValueError(f"Changed fixture bytes: {entry['path']}")
        validator.validate(read(path))
    return len(manifest["fixtures"])


def check_migration_order(entries, published_prefix):
    """The manifest defines apply order; filenames do not define positions.

    The portable published baseline catches insertions before a database runs.
    The runner additionally checks every database's applied positions/checksums.
    """
    files = [item["file"] for item in entries]
    if len(files) != len(set(files)):
        raise ValueError("Migration names must be unique")
    if entries[:len(published_prefix)] != published_prefix:
        raise ValueError("Published migration prefix changed or reordered")


def check_manifests(ownership):
    migration = read(CONTRACTS / "migrations.json")
    files = [item["file"] for item in migration["migrations"]]
    check_migration_order(migration["migrations"],
                          read(CONTRACTS / "migration-prefix.json")["migrations"])
    for item in migration["migrations"]:
        if owner_of("db/migrations/" + item["file"], ownership) != item["owner"]:
            raise ValueError(f"Migration owner mismatch: {item['file']}")
    tables = read(CONTRACTS / "table-keys.json")["tables"]
    if len(tables) != migration["business_table_count"] or len({t["table"] for t in tables}) != len(tables):
        raise ValueError("Business table count differs from migration manifest or contains duplicate tables")
    actual = {}
    definitions = read(CONTRACTS / "schema/writers.schema.json")["$defs"]
    for table in tables:
        group = table["table"].split(".")[0]
        actual[group] = actual.get(group, 0) + 1
        if table["key"] != definitions[table["table"]]["x-key"]:
            raise ValueError(f"Writer key drift: {table['table']}")
        if group in {"conv", "serve"} and "workspace_id" not in table["key"]:
            raise ValueError(f"Unscoped key: {table['table']}")
    if actual != migration["schema_table_counts"]:
        raise ValueError("Migration schema table counts differ from writer contracts")
    profiles = read(CONTRACTS / "tools/profiles.json")
    if (len(profiles["evidence"]) != 10 or len(profiles["edit"]) != 7
            or 'plan_edit' not in profiles['edit'] or profiles['servers'].get('plan_edit') != 'harness'
            or profiles.get('routing') != ['route_decision']
            or 'route_decision' in profiles['evidence'] + profiles['edit']):
        raise ValueError("Cut tool profile size drift")
    if set(profiles.get('planning', [])) != {'submit_plan', 'ask_user', 'decline', 'report_not_held', 'wrong_skill', 'catalogue_search', 'catalogue_coverage', 'summary_draft'}:
        raise ValueError('Planning tool profile drift')
    tools = set(profiles["evidence"] + profiles["edit"] + profiles['planning'] + profiles['routing'] + profiles.get('web', []))
    if set(profiles["servers"]) != tools or profiles["servers"]["render_widget"] != "rail-workspace":
        raise ValueError("Tool hosting mismatch")
    return len(tables), len(files)


def check_generation():
    spec = importlib.util.spec_from_file_location("contract_generation", CONTRACTS / "generate.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    for relative, expected in module.outputs().items():
        path = ROOT / relative
        if not path.exists() or path.read_text() != expected:
            raise ValueError(f"Stale generated contract: {relative}")


def main():
    ownership = read(CONTRACTS / "ownership.json")
    check_ownership(ownership)
    schemas, registry = check_schemas()
    valid, invalid = check_examples(registry)
    fixtures = check_fixtures(registry)
    tables, migrations = check_manifests(ownership)
    check_generation()
    for directory in ["contracts", "src/railway_engine/contracts", "web/src/generated", "tests/fixtures/contracts"]:
        for path in (ROOT / directory).rglob("*"):
            if path.is_file() and "__pycache__" not in path.parts and owner_of(path.relative_to(ROOT).as_posix(), ownership) != "C":
                raise ValueError(f"Contract artifact outside C ownership: {path}")
    print(f"contracts OK: {len(schemas)} schemas; {valid} valid / {invalid} invalid examples; "
          f"{fixtures} fixture sets; {tables} tables; {migrations} migrations; bindings and ownership checked")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, KeyError, FileNotFoundError) as exc:
        print(f"contracts FAILED: {exc}", file=sys.stderr)
        raise SystemExit(1)
