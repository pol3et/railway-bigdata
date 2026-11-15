"""Freeze tests: these exercise contracts, not the future service implementations."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest
from jsonschema import Draft202012Validator, FormatChecker
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[3]
CONTRACTS = ROOT / "contracts"
FIXTURES = ROOT / "tests/fixtures/contracts/examples"
SCHEMAS = {
    "record", "writers", "value", "column", "artifact", "acquisition", "jobs",
    "handoff", "doc-model", "document-read", "model", "request-context", "result",
    "widget", "widget-error", "execution", "selection", "cell-view", "view",
    "answer", "stream", "feedback", "review-bundle", "label-return", "prelabel",
    "golden-case", "page-gold", "internal-ports",
}
TOOLS = {
    "final_answer", "route_decision", "catalog_search", "stats_query", "record_get",
    "docs_search", "docs_read", "analyze", "render_widget", "step_rescale",
    "step_append", "widget_annotate",
}
HOST = {
    "workspace_id", "user_id", "conversation_id", "agent_run_id", "task_id",
    "turn_id", "tool_call_id", "idempotency_key", "origin", "base_version", "task",
    "source_asof", "system_asof",
}


def read(path):
    assert path.is_file(), f"Missing frozen contract: {path.relative_to(ROOT)}"
    return json.loads(path.read_text())


@pytest.fixture
def registry():
    schemas = list(CONTRACTS.rglob("*.schema.json"))
    return Registry().with_resources(
        (schema["$id"], Resource.from_contents(schema))
        for schema in (read(path) for path in schemas)
    )


def validator(relative, registry):
    schema = read(CONTRACTS / relative)
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema, registry=registry, format_checker=FormatChecker())


def cases():
    return read(CONTRACTS / "examples/manifest.json")["examples"]


def valid_example(name):
    return next(c["instance"] for c in cases() if c["valid"] and c["name"] == name)


def test_contract_examples_validate(registry):
    assert SCHEMAS <= {p.name.removesuffix(".schema.json") for p in (CONTRACTS / "schema").glob("*.schema.json")}
    seen = set()
    for case in cases():
        errors = list(validator(case["schema"], registry).iter_errors(case["instance"]))
        assert (not errors) == case["valid"], (case["name"], [e.message for e in errors])
        if case["valid"]:
            seen.add(case["schema"].split("#")[0])
    assert {f"schema/{s}.schema.json" for s in SCHEMAS} <= seen
    assert {"stale_scope", "partial_status", "unsolicited_ir", "unknown_enum"} <= {c["name"] for c in cases() if not c["valid"]}


@pytest.mark.parametrize("tool", sorted(TOOLS))
def test_model_schema_excludes_host_context(tool, registry):
    model = validator(f"tools/{tool}.model.schema.json", registry)
    args = valid_example(tool)
    assert model.is_valid(args)
    for key in HOST:
        assert not model.is_valid({**args, key: "forged"}), (tool, key)
    full = validator(f"tools/{tool}.host.schema.json", registry)
    assert full.is_valid({"arguments": args, "context": valid_example("request_context")})
    assert not full.is_valid({"arguments": args})


@pytest.mark.parametrize("tool", sorted(TOOLS))
def test_all_required_nullable_fields(tool, registry):
    schema = read(CONTRACTS / f"tools/{tool}.model.schema.json")
    args = valid_example(tool)
    check = validator(f"tools/{tool}.model.schema.json", registry)
    # Omitting any field (including a field whose valid value is null) must fail.
    for key in args:
        missing = {k: v for k, v in args.items() if k != key}
        assert not check.is_valid(missing), (tool, key)
    assert schema.get("additionalProperties") is False or "$ref" in schema


def run(*args):
    result = subprocess.run([sys.executable, *args], cwd=ROOT, text=True, capture_output=True)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout


def test_generated_python_types_match_schema():
    assert (CONTRACTS / "generate.py").exists(), "Binding generator is missing"
    run("contracts/generate.py", "--check", "--target", "python")
    path = ROOT / "src/railway_engine/contracts/generated.py"
    spec = importlib.util.spec_from_file_location("frozen_contracts", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert set(module.RequestContext.__required_keys__) == HOST
    assert module.StatsQueryArguments.__annotations__["as_of"] == type(None)
    assert set(module.Record.__required_keys__) == {
        "id", "kind", "lineage_key", "reading_id", "evidence_id", "known_from",
        "known_from_basis", "recorded_at", "state",
    }


def test_generated_web_types_match_schema():
    assert (CONTRACTS / "generate.py").exists(), "Binding generator is missing"
    run("contracts/generate.py", "--check", "--target", "web")
    # A negative TypeScript consumer is checked by the acceptance script when tsc is installed.
    assert (ROOT / "web/src/generated/contracts.ts").is_file()
    assert (ROOT / "web/src/generated/view-module.ts").is_file()


def load_checker():
    path = CONTRACTS / "check.py"
    assert path.exists(), "Contract acceptance checker is missing"
    spec = importlib.util.spec_from_file_location("contract_checker", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_owned_paths_do_not_overlap():
    checker = load_checker()
    ownership = read(CONTRACTS / "ownership.json")
    checker.check_ownership(ownership)
    assert checker.owner_of("web/src/generated/contracts.ts", ownership) == "C"
    assert checker.owner_of("src/railway_engine/documents/parse/__init__.py", ownership) == "E"
    assert checker.owner_of("db/migrations/0018e_storage_register.sql", ownership) == "R"
    assert checker.owner_of("tests/fixtures/contracts/examples/statistics.json", ownership) == "C"
    invalid = copy.deepcopy(ownership)
    invalid["paths"].append({"path": "contracts/schema", "owner": "P", "kind": "tree"})
    with pytest.raises(ValueError, match="overlap"):
        checker.check_ownership(invalid)


def test_example_fixture_truth_labels():
    manifest = read(FIXTURES / "manifest.json")
    expected = {"audit.json", "statistics.json", "widget-followup.json", "document-question.json", "negative-cases.json"}
    assert expected <= {e["path"] for e in manifest["fixtures"]}
    for entry in manifest["fixtures"]:
        raw = (FIXTURES / entry["path"]).read_bytes()
        assert hashlib.sha256(raw).hexdigest() == entry["sha256"]
        fixture = json.loads(raw)
        assert fixture["pool"] == "dev"
        assert fixture["course_evidence"] is False
        assert fixture["truth_basis"] in {"specification_quoted", "synthetic", "mixed_explicit"}
        assert fixture["source_manifest"] and fixture["scope"] and fixture["cases"]
        for case in fixture["cases"]:
            assert {"input", "expected", "expected_calls", "expected_stream", "state_effects"} <= case.keys()
            assert case["truth_basis"] in {"specification_quoted", "synthetic"}
    stats = read(FIXTURES / "statistics.json")
    annual = stats["cases"][0]
    assert annual["expected"]["requested_rows"] == 28
    rows = {(r["geo"], r["period"]): r for r in annual["input"]["records"]}
    for geo, period, value in [("AT", "2010", "10263"), ("AT", "2023", "14435"), ("HU", "2010", "7653"), ("HU", "2014", "7710")]:
        assert rows[geo, period]["value"] == value
    for year in range(2015, 2024):
        assert rows["HU", str(year)]["value"] is None
        assert rows["HU", str(year)]["missing_reason"] == "not_observed"
    assert annual["expected"]["refused"] == [{"geo": "HU", "code": "ENDPOINT_MISSING", "period": "2023"}]


def test_migration_manifest_order_and_counts():
    manifest = read(CONTRACTS / "migrations.json")
    files = [m["file"] for m in manifest["migrations"]]
    assert len(files) == len(set(files))
    assert files.index("0018e_storage_register.sql") < files.index("0019_grants.sql") < files.index("0021a_catalogue_reference.sql")
    assert manifest["business_table_count"] == 80
    assert sum(manifest["schema_table_counts"].values()) == 80
    assert len(manifest["schema_table_counts"]) == 14
    assert "0020_tests.sql" not in files


def test_value_transport_and_stored_query_boundary(registry):
    result = validator("schema/value.schema.json", registry)
    observed = valid_example("value")
    assert result.is_valid(observed)
    for bad in [10263, 0.1, "NaN", "Infinity", "1e3"]:
        assert not result.is_valid({**observed, "value": bad})
    for bad in ["partial", "derived", "estimated"]:
        assert not result.is_valid({**observed, "value_status": bad})
    assert not result.is_valid({**observed, "value": None})
    assert not result.is_valid({**observed, "missing_reason": "not_observed"})
    stored_schema = read(CONTRACTS / "schema/value.schema.json")
    stored = Draft202012Validator({"$ref": stored_schema["$id"] + "#/$defs/StoredObservation"}, registry=registry)
    assert not stored.is_valid({**observed, "value_status": "filled"})
    assert not stored.is_valid({**observed, "cell_flags": ["partial"]})
    assert not stored.is_valid({**observed, "value": None, "value_status": None, "missing_reason": "incomplete_period"})


@pytest.mark.parametrize("tool,field,value", [
    ("stats_query", "as_of", "2026-11-01"), ("stats_query", "rollup_to", "A"),
    ("stats_query", "other_publishers", "check"), ("stats_query", "frequency", "M"),
    ("step_rescale", "method", "minmax"), ("render_widget", "preset", "figure"),
    ("analyze", "recipe", "cagr"), ("docs_read", "document_id", "doc-for-page-mode"),
])
def test_deferred_features_rejected(tool, field, value, registry):
    check = validator(f"tools/{tool}.model.schema.json", registry)
    assert not check.is_valid({**valid_example(tool), field: value})


def test_job_model_attribution_and_unknown_usage(registry):
    model = validator("schema/model.schema.json", registry)
    call = valid_example("model")
    assert model.is_valid(call)
    wrong = copy.deepcopy(call)
    wrong["run_ref"]["run_id"] = "job-and-agent-is-ambiguous"
    assert not model.is_valid(wrong)
    context = validator("schema/request-context.schema.json", registry)
    assert not context.is_valid({k: v for k, v in valid_example("request_context").items() if k != "workspace_id"})


def test_blind_bundle_rejects_proposal_leak(registry):
    bundle = valid_example("review_bundle_blind")
    check = validator("schema/review-bundle.schema.json", registry)
    assert check.is_valid(bundle)
    leaked = copy.deepcopy(bundle)
    leaked["items"][0]["prelabel"] = valid_example("prelabel")
    assert not check.is_valid(leaked)


def test_contract_acceptance():
    load_checker()
    assert "contracts OK" in run("contracts/check.py")
