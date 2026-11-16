"""Public accepted catalogue vocabulary, without observations or source prose."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
QUESTION = "Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2023; show both series, the visual gap, and each country's change."


def candidates():
    from railway_engine.runtime.routing.statistics import candidate_projection
    seed = json.loads((ROOT / "config/catalogue/reference.json").read_text())["tables"]
    return candidate_projection({plural: [dict(row, status="accepted") for row in seed[single]]
        for plural, single in (("metrics", "metric"), ("terms", "term"), ("bindings", "metric_binding"))})


def query_args(end="2014", geos=None):
    return dict(metric_id="rail.passenger_km", binding_id=None, geo=geos or ["HU", "AT"], frequency="A",
        period_from="2010", period_to=end, rollup_to=None, dim1=None, values1=[], dim2=None, values2=[],
        group_by=[], other_publishers="none", as_of=None)


def analysis_args(handle, end="2014"):
    return dict(handle=handle, recipe="difference", left_row_id=None, right_row_id=None,
        from_period="2010", to_period=end, base_period=None, per=["geo"])


def frozen_results(db, ctx, end="2014"):
    from uuid import uuid4
    from datetime import datetime, UTC, timedelta
    from railway_engine.tools.evidence.snapshot import freeze, load
    from railway_engine.tools.evidence.service import EvidenceTools
    from railway_engine.runtime.routing.statistics import resolve_request, candidate_projection
    from railway_engine.runtime.loop.statistics_scope import bind_scope
    expiry = (datetime.now(UTC) + timedelta(seconds=90)).isoformat()
    handle = freeze(db, ctx, expires_at=expiry)
    manifest = load(db, ctx, handle)
    slots = resolve_request(QUESTION.replace("2023", end), candidates=candidate_projection(manifest["catalogue"]))
    scope = bind_scope(slots, manifest=manifest, manifest_handle=handle)
    evidence = EvidenceTools(db, manifest_handle=handle, expires_at=expiry)
    source = evidence.call("stats_query", query_args(end), ctx | {"idempotency_key": str(uuid4())})
    assert source["ok"], source
    analysis = evidence.call("analyze", analysis_args(source["handle"], end), ctx | {"idempotency_key": str(uuid4())})
    assert analysis["ok"], analysis
    return scope, evidence.result(ctx, source["handle"]), evidence.result(ctx, analysis["handle"]), manifest
