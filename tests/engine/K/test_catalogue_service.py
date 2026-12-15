"""Synthetic edge cases exercise choices independently of publisher values."""

import json
from copy import deepcopy
from pathlib import Path

import pytest

from railway_engine.catalogue import Catalogue, CatalogueError


@pytest.fixture
def catalogue():
    rows = json.loads(
        (
            Path(__file__).resolve().parents[3] / "config/catalogue/reference.json"
        ).read_text()
    )["tables"]
    snapshot = {
        k: deepcopy(rows[v])
        for k, v in [
            ("metrics", "metric"),
            ("semantics", "column_semantics"),
            ("bindings", "metric_binding"),
            ("policies", "preference_policy"),
            ("rules", "preference_rule"),
            ("terms", "term"),
        ]
    }
    for values in snapshot.values():
        for row in values:
            row["status"] = "accepted"
    snapshot.update(series=[], observations=[], projects=[])
    native_series = set()
    for b in snapshot["bindings"]:
        b.update(
            publisher_id="fixture-publisher",
            publisher_label="Synthetic publisher",
            source_key="eurostat-statistics",
        )
        for geo in ["HU"] if b["binding_key"].startswith("ksh.") else ["HU", "AT"]:
            identity = (b['dataset_id'], b['frequency'], json.dumps(b['native_filter'], sort_keys=True), geo)
            if identity in native_series:
                continue
            native_series.add(identity)
            sid = b["binding_key"] + ":" + geo
            snapshot["series"].append(
                {
                    "id": sid,
                    "dataset_id": b["dataset_id"],
                    "frequency": b["frequency"],
                    "dimensions": b["native_filter"] | {"geo": geo},
                }
            )
            for year in [2010, 2011]:
                period = str(year) if b["frequency"] == "A" else str(year) + "-Q1"
                snapshot["observations"].append(
                    {
                        "series_id": sid,
                        "period_key": period,
                        "has_value": True,
                        "missing_reason": None,
                        "flags": [],
                        "cell_flags": [],
                    }
                )
    return Catalogue(snapshot)


def test_primary_rank_counts_requested_periods_then_longer_history(catalogue):
    snap = deepcopy(catalogue.snapshot)
    first = next(
        b
        for b in snap["bindings"]
        if b["binding_key"] == "eurostat.rail_pa_total.mio_pkm"
    )
    other = first | {
        "id": "alternative",
        "binding_key": "alternative",
        "dataset_id": "alternative-dataset",
        "source_key": "other",
    }
    snap["bindings"].append(other)
    rule = next(r for r in snap["rules"] if r["binding_id"] == first["id"])
    snap["rules"].append(rule | {"binding_id": "alternative", "ordinal": 4})
    for geo in ["HU", "AT"]:
        snap["series"].append(
            {
                "id": "alternative:" + geo,
                "dataset_id": "alternative-dataset",
                "frequency": "A",
                "dimensions": {"geo": geo, "freq": "A", "unit": "MIO_PKM"},
            }
        )
        for year in ["2009", "2010", "2011"]:
            snap["observations"].append(
                {
                    "series_id": "alternative:" + geo,
                    "period_key": year,
                    "has_value": True,
                    "missing_reason": None,
                    "flags": [],
                    "cell_flags": [],
                }
            )
    assert (
        Catalogue(snap).select_binding(
            "rail.passenger_km", ["HU", "AT"], "A", "2010", "2011"
        )["binding_id"]
        == "alternative"
    )
    for o in snap["observations"]:
        if o["series_id"] == "alternative:HU" and o["period_key"] == "2011":
            o.update(has_value=False, missing_reason="suppressed")
    assert (
        Catalogue(snap).select_binding(
            "rail.passenger_km", ["HU", "AT"], "A", "2010", "2011"
        )["binding_id"]
        == first["binding_key"]
    )


def test_no_single_binding_covers_all_places(catalogue):
    with pytest.raises(CatalogueError, match="AMBIGUOUS_PRIMARY"):
        catalogue.select_binding("rail.passenger_km", ["HU", "ZZ"], "A", "2010", "2011")


def test_country_budget_accepts_forty_and_rejects_forty_one(catalogue):
    geos = [f"XX{i}" for i in range(40)]
    coverage = catalogue.coverage("eurostat.rail_pa_total.mio_pkm", geos, "2010", "2011")
    assert set(coverage["by_geo"]) == set(geos)
    with pytest.raises(CatalogueError, match="INVALID_GEOGRAPHIES"):
        catalogue.coverage("eurostat.rail_pa_total.mio_pkm", geos + ["XX40"], "2010", "2011")


@pytest.mark.parametrize(
    "change",
    [{"rollup_to": "A"}, {"other_publishers": "check"}, {"as_of": "2020-01-01"}],
)
def test_deferred_operations_fail_explicitly(catalogue, change):
    with pytest.raises(CatalogueError, match="DEFERRED_FEATURE"):
        catalogue.select_binding(
            "rail.passenger_km", ["HU"], "A", "2010", "2011", **change
        )


def test_search_pagination_and_query_bound_cursor(catalogue):
    first = catalogue.search(query="rail", kind="bindings", limit=2)
    second = catalogue.search(
        query="rail", kind="bindings", limit=2, cursor=first["next_cursor"]
    )
    assert len(first["entries"]) == len(second["entries"]) == 2
    assert {e["binding_id"] for e in first["entries"]}.isdisjoint(
        e["binding_id"] for e in second["entries"]
    )
    with pytest.raises(CatalogueError, match="INVALID_CURSOR"):
        catalogue.search(
            query="passengers", kind="bindings", cursor=first["next_cursor"]
        )


@pytest.mark.parametrize("cursor", ["!", "W10=", "bnVsbA==", "e30="])
def test_malformed_cursor_is_a_typed_refusal(catalogue, cursor):
    with pytest.raises(CatalogueError, match="INVALID_CURSOR"):
        catalogue.search(query="rail", cursor=cursor)


def test_exact_alias_returns_only_existing_unique_project(catalogue):
    snapshot = deepcopy(catalogue.snapshot)
    snapshot["projects"] = [
        {"target_key": "project:koralm", "project_id": "published-project"}
    ]
    assert (
        Catalogue(snapshot).resolve_project_alias(" Koralmbahn ")["project_id"]
        == "published-project"
    )
    snapshot["projects"].append(
        {"target_key": "project:koralm", "project_id": "another-project"}
    )
    assert (
        Catalogue(snapshot).resolve_project_alias(" Koralmbahn ")["status"]
        == "ambiguous"
    )


def test_zero_is_observed_and_missing_grid_is_not_zero(catalogue):
    coverage = catalogue.coverage(
        "eurostat.rail_pa_total.mio_pkm", ["HU"], "2009", "2012"
    )
    assert coverage["cells_observed"] == 2
    assert coverage["missing"] == [
        {"geo": "HU", "period": "2009", "missing_reason": "outside_span"},
        {"geo": "HU", "period": "2012", "missing_reason": "outside_span"},
    ]


@pytest.mark.parametrize(
    "start,end",
    [("2010", "2110"), ("2010", "2009"), ("2010-Q1", "2011"), ("0000", "0001")],
)
def test_invalid_or_unbounded_period_refused(catalogue, start, end):
    with pytest.raises(CatalogueError, match="INVALID_PERIOD"):
        catalogue.select_binding("rail.passenger_km", ["HU"], "A", start, end)
