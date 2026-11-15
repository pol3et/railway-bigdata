from copy import deepcopy
from dataclasses import replace
import pytest
from .fixtures import frozen_results, query_args, analysis_args


def test_admission_rejects_each_changed_slot_before_mutation(db, ctx):
    from railway_engine.runtime.loop.statistics_scope import admit_call
    from railway_engine.runtime.routing.statistics import ScopeError
    scope, source, analysis, manifest = frozen_results(db, ctx, "2023")
    admit_call(scope, "stats_query", query_args("2023"), source_handle=None)
    for override in (dict(metric_id="rail.passengers"), dict(geo=["HU"]), dict(frequency="Q"),
                     dict(period_from="2011"), dict(period_to="2014"), dict(binding_id="national"),
                     dict(rollup_to="A"), dict(other_publishers="check"), dict(dim1="unit", values1=["THS_PAS"])):
        with pytest.raises(ScopeError, match="scope"):
            admit_call(scope, "stats_query", query_args("2023") | override, source_handle=None)
    args = analysis_args(source["handle"], "2023")
    for override in (dict(handle="foreign"), dict(to_period="2014"), dict(recipe="percent_change"), dict(per=[])):
        with pytest.raises(ScopeError):
            admit_call(scope, "analyze", args | override, source_handle=source["handle"])
    assert db.execute("SELECT count(*) FROM serve.widget_version").fetchone()[0] == 0


def test_full_results_and_frozen_defaults(db, ctx):
    from railway_engine.runtime.loop.statistics_scope import check_results, bind_scope
    from railway_engine.runtime.routing.statistics import resolve_request, candidate_projection
    scope, source, analysis, manifest = frozen_results(db, ctx)
    checked = check_results(scope, source, analysis)
    assert checked.status == "completed" and checked.successful_countries == ("AT", "HU")
    default = bind_scope(resolve_request("Compare passenger traffic HU and AT", candidates=candidate_projection(manifest["catalogue"])),
        manifest=manifest, manifest_handle=scope.manifest_handle)
    assert default.frequency == "A" and default.assumptions
    assert default.binding_version_id == scope.binding_version_id
    assert default.period_from == "2004"  # Public binding includes held years before the example.


def test_missing_endpoints_keep_full_grid_and_all_gaps(db, ctx):
    from railway_engine.runtime.loop.statistics_scope import check_results
    scope, source, analysis, _ = frozen_results(db, ctx, "2023")
    check = check_results(scope, source, analysis)
    assert check.status == "partial" and check.finish_reason == "PARTIAL_COVERAGE"
    assert len(source["data"]) == 28
    assert len(check.missing_cells) > 8
    assert {row[0] for row in check.missing_cells} == {"HU"}
    assert check.refused_countries == ("HU",)
    assert check.successful_countries == ("AT",)
    assert any("2023" in row["detail"] for row in check.coverage)


def test_duplicate_stale_foreign_and_omitted_rows_rejected(db, ctx):
    from railway_engine.runtime.loop.statistics_scope import check_results
    from railway_engine.runtime.routing.statistics import ScopeError
    scope, source, analysis, _ = frozen_results(db, ctx)
    broken = []
    a = deepcopy(source); a["data"].append(a["data"][0]); broken.append((a, analysis))
    a = deepcopy(source); a["data"].pop(); broken.append((a, analysis))
    a = deepcopy(analysis); a["data"].append(a["data"][0]); broken.append((source, a))
    a = deepcopy(analysis); a["render_tables"]["calculation"]["arguments"]["handle"] = "old"; broken.append((source, a))
    a = deepcopy(source); a["render_tables"]["manifest_handle"] = "foreign"; broken.append((a, analysis))
    a = deepcopy(source); a["render_tables"]["binding"]["binding_version_id"] = "foreign"; broken.append((a, analysis))
    a = deepcopy(analysis); a["render_tables"]["row_lineage"] = {}; broken.append((source, a))
    for s, a in broken:
        with pytest.raises(ScopeError): check_results(scope, s, a)


def test_value_distinctions_and_coverage_overflow(db, ctx):
    """SYNTHETIC mutations of stored rows exercise checker boundaries, not public facts."""
    from railway_engine.runtime.loop.statistics_scope import check_results
    from railway_engine.runtime.routing.statistics import ScopeError
    scope, source, analysis, _ = frozen_results(db, ctx)
    for reason in ("not_applicable", "incomplete_period", "suppressed"):
        s = deepcopy(source)
        row = next(r for r in s["data"] if r["values"] == dict(geo="HU", period="2012", value=r["values"]["value"]))
        row["values"]["value"] = None
        row["cells"]["value"].update(value=None, value_status=None, missing_reason=reason)
        checked = check_results(scope, s, analysis)
        assert checked.status == ("completed" if reason == "not_applicable" else "partial")
        assert checked.successful_countries == ("AT", "HU")
        assert ("HU", "2012", reason) in checked.missing_cells if reason != "not_applicable" else not checked.missing_cells


def test_empty_and_unrepresentable_grid_refuse_before_writes(db, ctx):
    from railway_engine.runtime.loop.statistics_scope import check_results
    from railway_engine.runtime.routing.statistics import ScopeError
    scope, source, _, _ = frozen_results(db, ctx)
    s = deepcopy(source)
    for row in s["data"]:
        row["values"]["value"] = None
        row["cells"]["value"].update(value=None, value_status=None, missing_reason="not_observed")
    with pytest.raises(ScopeError) as exc: check_results(scope, s, None)
    assert exc.value.code == "NO_EVIDENCE"
    scope = replace(scope, period_from="1900", period_to="1999")
    s = deepcopy(source); s["data"] = []
    s["render_tables"]["query_ref"]["arguments"].update(period_from="1900", period_to="1999")
    for geo in scope.geos:
        for year in range(1900, 2000):
            row = deepcopy(source["data"][0]); row["row_id"] = f"{geo}:{year}"
            row["values"].update(geo=geo, period=str(year))
            if year > 1900:
                row["values"]["value"] = None
                row["cells"]["value"].update(value=None, value_status=None, missing_reason="suppressed" if year % 2 else "not_observed")
            s["data"].append(row)
            s["render_tables"]["row_lineage"][row["row_id"]] = source["render_tables"]["row_lineage"][source["data"][0]["row_id"]]
    with pytest.raises(ScopeError) as exc: check_results(scope, s, None)
    assert exc.value.code == "REQUEST_SCOPE_TOO_LARGE"


@pytest.mark.parametrize("variant,reason", [("partial", "PARTIAL_ENDPOINT"), ("incomplete_period", "ENDPOINT_MISSING"), ("zero", "BASE_ZERO")])
def test_synthetic_endpoint_refusals_keep_other_country(db, ctx, variant, reason):
    from railway_engine.calculations import Executor, Source
    from railway_engine.runtime.loop.statistics_scope import check_results
    scope, source, analysis, _ = frozen_results(db, ctx)
    source, analysis = deepcopy(source), deepcopy(analysis)
    row = next(r for r in source["data"] if r["values"]["geo"] == "HU" and r["values"]["period"] == "2010")
    if variant == "partial": row["cells"]["value"]["cell_flags"].append("partial")
    elif variant == "zero":
        row["cells"]["value"]["value"] = row["values"]["value"] = "0"
        scope = replace(scope, recipe="percent_change")
    else:
        row["cells"]["value"].update(value=None, value_status=None, missing_reason=variant)
        row["values"]["value"] = None
    args = analysis_args(source["handle"]) | dict(recipe=scope.recipe)
    computed = Executor(db).analyze(Source(source["data"], source["columns"], source["render_tables"]["row_lineage"], **source["render_tables"]["source_metadata"]), args)
    analysis["data"] = computed["rows"]
    analysis["render_tables"].update(calculation=dict(arguments=args, refused=computed["refused"]), row_lineage=computed["row_lineage"])
    check = check_results(scope, source, analysis)
    assert check.status == "partial" and check.successful_countries == ("AT",) and check.refused_countries == ("HU",)
    assert computed["refused"][0]["reason"] == reason
