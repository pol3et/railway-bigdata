from uuid import uuid4
import importlib.util

from railway_engine.calculations.contracts import validator
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions.storage import read_complete
from test_snapshot import expiry


def arguments(**kw):
    return dict(metric_id="rail.passenger_km", binding_id=None, geo=["HU", "AT"], frequency="A",
        period_from="2010", period_to="2014", rollup_to=None, dim1=None, values1=[], dim2=None,
        values2=[], group_by=[], other_publishers="none", as_of=None) | kw


def service(db, ctx):
    assert importlib.util.find_spec("railway_engine.tools.evidence.service"), "Evidence dispatch missing"
    from railway_engine.tools.evidence.service import EvidenceTools
    from railway_engine.tools.evidence.snapshot import freeze
    handle = freeze(db, ctx, expires_at=expiry())
    return EvidenceTools(db, manifest_handle=handle, expires_at=expiry())


def test_query_all_ids_exact_change_and_missing_endpoint(db, ctx):
    te = service(db, ctx)
    result = te.call("stats_query", arguments(), ctx | {"idempotency_key": "query"})
    assert result["ok"], result
    validator("schema/result.schema.json").validate(result)
    assert result["row_count"] == 10
    metadata = te.facts(ctx, result["handle"])
    assert len(metadata["rows"]) == 10
    stored = read_complete(ServingStore(db), ctx, result["handle"])
    assert len(stored["data"]) == 10
    analysis = te.call("analyze", dict(handle=result["handle"], recipe="difference", left_row_id=None,
        right_row_id=None, from_period="2010", to_period="2014", base_period=None, per=["geo"]),
        ctx | {"idempotency_key": "analysis"})
    assert analysis["ok"], analysis
    assert {r["geo"]: r["value"] for r in analysis["data"]["rows"]} == {"AT": "1718", "HU": "57"}
    validator("schema/result.schema.json").validate(analysis)
    missing = te.call("stats_query", arguments(geo=["HU"], period_to="2023"), ctx | {"idempotency_key": "missing"})
    refusal = te.call("analyze", dict(handle=missing["handle"], recipe="difference", left_row_id=None,
        right_row_id=None, from_period="2010", to_period="2023", base_period=None, per=["geo"]),
        ctx | {"idempotency_key": "refusal"})
    assert refusal["data"]["rows"] == []
    assert refusal["data"]["refused"][0]["reason"] == "ENDPOINT_MISSING"


def test_unknown_tools_and_forged_context_are_refused(db, ctx):
    te = service(db, ctx)
    assert te.call("unknown_tool", {}, ctx)["code"] == "UNSUPPORTED_FEATURE"
    assert te.call("docs_search", {}, ctx)["code"] == "INVALID_ARGUMENT"
    forged = arguments() | {"workspace_id": str(uuid4())}
    assert te.call("stats_query", forged, ctx)["code"] == "INVALID_ARGUMENT"


def test_catalogue_and_record_lookup_contracts(db, ctx):
    te = service(db, ctx)
    result = te.call("catalog_search", dict(query="passenger kilometres", kind="metrics", metric_id=None,
        binding_id=None, dimension_id=None, limit=8, cursor=None, as_of=None), ctx | {"idempotency_key": "cat"})
    assert result["ok"], result
    validator("schema/result.schema.json").validate(result)
    assert result["data"]["entries"][0]["metric_id"] == "rail.passenger_km"
    query = te.call("stats_query", arguments(), ctx | {"idempotency_key": "series"})
    rid = query["data"]["rows"][0]["row_id"]
    from railway_engine.tools.evidence.snapshot import load
    captured = next(c for c in load(db, ctx, te.manifest_handle)["captures"] if c["record_id"] == rid)
    validator("schema/writers.schema.json#/$defs/stats.observation").validate(captured["observation"])
    record = te.call("record_get", {"record_id": rid, "as_of": None}, ctx | {"idempotency_key": "record"})
    assert record["ok"], record
    validator("schema/result.schema.json").validate(record)
    assert record["data"]["rows"][0]["record"]["id"] == rid
