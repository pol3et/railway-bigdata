"""Freeze tests: these exercise contracts, not the future service implementations."""
from __future__ import annotations

import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import shutil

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
    "catalogue_search", "catalogue_coverage",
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
    assert manifest["business_table_count"] == len(read(CONTRACTS/"table-keys.json")["tables"])
    assert sum(manifest["schema_table_counts"].values()) == manifest["business_table_count"]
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


def test_synthetic_document_bytes_and_geometry():
    from pypdf import PdfReader

    path = ROOT / "tests/fixtures/contracts/sources/rotated-cropbox.pdf"
    assert path.is_file(), "Synthetic geometry fixture has not been created"
    reader = PdfReader(path)
    assert len(reader.pages) == 2
    page = reader.pages[0]
    assert page.rotation == 90
    assert list(page.cropbox) == [20, 30, 220, 330]
    assert "SYNTHETIC CONTRACT FIXTURE" in page.extract_text()
    assert reader.pages[1].extract_text() == ""
    fixture = read(FIXTURES / "document-question.json")
    geometry = next(c for c in fixture["cases"] if c["id"] == "rotated_cropbox")
    assert geometry["expected"]["page_size_pt"] == {"width": 300, "height": 200}
    assert geometry["expected"]["bbox"] == [60, 40, 90, 100]
    assert geometry["expected"]["bbox_norm"] == [0.2, 0.2, 0.3, 0.5]


def test_shared_fixture_contracts_and_source_hashes(registry):
    manifest = read(FIXTURES / "manifest.json")
    for entry in manifest["sources"]:
        path = ROOT / entry["path"]
        assert path.is_file()
        assert hashlib.sha256(path.read_bytes()).hexdigest() == entry["sha256"]
    for entry in manifest["fixtures"]:
        fixture = read(FIXTURES / entry["path"])
        validator("schema/fixture.schema.json", registry).validate(fixture)
        for case in fixture["cases"]:
            for call in case["expected_calls"]:
                validator(f"tools/{call['tool']}.host.schema.json", registry).validate(
                    {"arguments": call["arguments"], "context": case["input"]["context"]})


def test_generated_web_types_compile():
    candidates = [ROOT / p for p in ["tests/engine/C/.tools/node_modules/typescript/bin/tsc",
                                    "web/node_modules/typescript/bin/tsc"]]
    compiler = next((p for p in candidates if p.is_file()), None)
    command = ["node", str(compiler)] if compiler else [shutil.which("tsc") or ""]
    assert command[0], "Install TypeScript in web/ or tests/engine/C/.tools for acceptance"
    source = ROOT / "tests/engine/C/types-consumer.ts"
    assert source.is_file(), "The positive/negative TypeScript consumer is missing"
    result = subprocess.run([*command, "--strict", "--noEmit", "--target", "ES2020",
                             "--module", "esnext", "--moduleResolution", "bundler", str(source)],
                            cwd=ROOT, text=True, capture_output=True)
    assert result.returncode == 0, result.stdout + result.stderr


def definition_validator(file, definition, registry):
    schema = read(CONTRACTS / f"schema/{file}.schema.json")
    return Draft202012Validator({"$ref": schema["$id"] + "#/$defs/" + definition},
                                registry=registry, format_checker=FormatChecker())


def test_stored_result_can_hold_a_passage(registry):
    row = read(ROOT / "tests/fixtures/C/serve.derived_result.json")
    row.update(kind="passage_window", output=valid_example("document_read"),evidence_manifest_sha=None)
    definition_validator("writers", "serve.derived_result", registry).validate(row)


def test_compact_search_preview_cannot_exceed_eight_hits(registry):
    result = copy.deepcopy(valid_example("result"))
    hit = {
        "passage_id": "00000000-0000-4000-8000-000000000001",
        "document_id": "00000000-0000-4000-8000-000000000002",
        "title": "Synthetic", "issuer": "Fixture", "issued_date": None,
        "language": "en", "heading_path": [], "page": 1, "snippet": "Fixture quote.",
        "strength": "text_layer_verified", "evidence_id": "00000000-0000-4000-8000-000000000003",
        "retention": "original_bytes", "display": "full", "bbox_norm": None, "keyword_engine": "builtin",
    }
    result.update(kind="docs_search", handle_kind="passage_set", row_count=9, matched_count=9,
                  preview_count=8, preview_truncated=True,
                  data={"hits": [hit] * 9, "documents_considered": 1,
                        "fetch_candidates": [], "keyword_engine": "builtin"})
    check = validator("schema/result.schema.json", registry)
    assert not check.is_valid(result)
    result["data"]["hits"] = [hit] * 8
    assert check.is_valid(result)


def test_typed_writer_rejects_wrong_record_kind(registry):
    row = read(ROOT / "tests/fixtures/C/fact.claim.json")
    envelope = copy.deepcopy(valid_example("record"))
    check = validator("schema/writers.schema.json", registry)
    request = {"table": "fact.claim", "record": envelope, "row": row}
    envelope["kind"] = "observation"
    assert not check.is_valid(request)
    envelope["kind"] = "claim"
    assert check.is_valid(request)


def test_numeric_document_cell_requires_status(registry):
    row = read(ROOT / "tests/fixtures/C/doc.table_cell.json")
    row.update(value_num="12.50", value_status=None, missing_reason=None)
    check = definition_validator("writers", "doc.table_cell", registry)
    assert not check.is_valid(row)
    row["value_status"] = "observed"
    assert check.is_valid(row)


def test_result_stats_rows_obey_value_or_reason(registry):
    check = definition_validator("result", "StatsRow", registry)
    row = {"row_id": "r1", "values": {"geo": "HU", "period": "2023", "value": "1"},
           "value_status": None, "cell_flags": [], "missing_reason": None,
           "missing_detail": None, "flags": [], "evidence_ids": [], "corroboration": None}
    assert not check.is_valid(row)
    row["value_status"] = "observed"
    assert check.is_valid(row)
    row["values"]["value"] = None
    row["value_status"] = None
    row["missing_reason"] = "not_observed"
    assert check.is_valid(row)


def test_link_lineage_requires_review_decision(registry):
    row = read(ROOT / "tests/fixtures/C/serve.result_input.json")
    row.update(role="link", decision_id=None)
    check = definition_validator("writers", "serve.result_input", registry)
    assert not check.is_valid(row)
    row["decision_id"] = "00000000-0000-4000-8000-000000000001"
    assert check.is_valid(row)


def test_tool_attempt_stores_arguments_without_duplicate_tool_name(registry):
    row = read(ROOT / "tests/fixtures/C/conv.tool_call.json")
    row.update(tool_name="stats_query", args=valid_example("stats_query"))
    definition_validator("writers", "conv.tool_call", registry).validate(row)


def test_exact_coverage_floor_has_no_rounded_comparison_threshold(registry):
    check = definition_validator("execution", "Coverage", registry)
    coverage = {"scope": "EU", "observed": 2, "expected": 3, "fraction": "0.666666666667",
                "weight_fraction": None, "missing_members": ["C"], "not_applicable_members": [],
                "observed_periods": 1, "expected_periods": 1, "method": "count", "floor": "2/3"}
    assert check.is_valid(coverage)
    # A display-rounded fraction must never become the comparison threshold.
    assert not check.is_valid({**coverage, "floor": "0.666666666667"})


def test_room_left_money_is_nullable_only_for_no_monetary_limit():
    schema = read(CONTRACTS / 'schema/model.schema.json')['$defs']['RoomLeft']
    check = Draft202012Validator(schema)
    assert check.is_valid({'money_left': None, 'calls_left_today': 10, 'state': 'normal'})
    assert check.is_valid({'money_left': 0, 'calls_left_today': 0, 'state': 'off'})
    assert not check.is_valid({'money_left': -1, 'calls_left_today': 10, 'state': 'normal'})
    assert not check.is_valid({'money_left': None, 'calls_left_today': 10, 'state': 'normal', 'reserved': 0})


@pytest.mark.parametrize("table", ["conv.run_control", "conv.stream_event"])
def test_stream_control_writer_rows_are_scoped_and_typed(table, registry):
    from uuid import uuid4
    ident = str(uuid4())
    event = {"seq": 1, "part_id": "r:" + ident, "type": "data-run", "data": {
        "status": "completed", "finish_reason": "answered", "widget_ids": [],
        "latency_ms": 1, "first_widget_ms": None, "spend_micros": 0, "budget": "settled"}}
    context = {key: None for key in HOST}
    context.update(workspace_id=ident, user_id=ident, conversation_id=ident,
        agent_run_id=ident, task_id=ident, turn_id=ident, origin="chat", idempotency_key=ident,
        source_asof="2026-11-16T00:00:00Z", system_asof="2026-11-16T00:00:00Z")
    request = dict(conversation_id=ident, report_id=ident, client_request_id=ident,
        message=dict(id=ident, text="Compare rail passengers"), selection=[], answer_to=None)
    row = (dict(workspace_id=ident, conversation_id=ident, run_id=ident, request=request,
        request_hash="0" * 64, context=context, lease_token=ident,
        heartbeat_at="2026-11-16T00:00:00Z", deadline_at="2026-11-16T00:00:45Z", active=True)
        if table.endswith("run_control") else
        dict(workspace_id=ident, run_id=ident, seq=1, event=event, display=None))
    check = definition_validator("writers", table, registry)
    check.validate(row)
    validator("schema/writers.schema.json", registry).validate(dict(table=table, record=None, row=row))
    check.validate({**row, "active": False} if "active" in row else {**row, "display": {"claims": []}})
    assert not check.is_valid({k: v for k, v in row.items() if k != "workspace_id"})
    field, invalid = ("active", "true") if "active" in row else ("seq", 0)
    assert not check.is_valid({**row, field: invalid})
    assert not check.is_valid({**row, "unexpected": 1})
    keys = {t["table"]: t["key"] for t in read(CONTRACTS / "table-keys.json")["tables"]}
    assert keys[table] == (["workspace_id", "run_id"] if "active" in row else ["workspace_id", "run_id", "seq"])


@pytest.fixture
def migration_order_checker():
    spec = importlib.util.spec_from_file_location("order_checker", CONTRACTS / "check.py")
    checker = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(checker)
    return checker.check_migration_order


@pytest.fixture
def published_migrations():
    return [{"file": "0001_base.sql", "owner": "C"},
            {"file": "0039_released.sql", "owner": "C"}]


def test_migration_order_rejects_mid_manifest_insertion(migration_order_checker, published_migrations):
    candidate = [published_migrations[0], {"file": "0035_late.sql", "owner": "C"},
                 published_migrations[1]]
    with pytest.raises(ValueError, match="prefix|reorder"):
        migration_order_checker(candidate, published_migrations)


def test_migration_order_accepts_tail_append_without_filename_sorting(migration_order_checker, published_migrations):
    migration_order_checker(published_migrations + [{"file": "0035_late.sql", "owner": "C"}],
                            published_migrations)


@pytest.mark.parametrize("change", ["duplicate", "swap", "delete", "renumber"])
def test_migration_order_preserves_unique_published_positions(change, migration_order_checker, published_migrations):
    candidate = copy.deepcopy(published_migrations)
    if change == "duplicate":
        candidate.append(candidate[0])
    elif change == "swap":
        candidate.reverse()
    elif change == "delete":
        candidate.pop()
    else:
        candidate[1]["file"] = "0040_released.sql"
    with pytest.raises(ValueError):
        migration_order_checker(candidate, published_migrations)
