"""Hand-checked cross-section operations without a database or hosted model."""

from copy import deepcopy

import pytest

from railway_engine.calculations import CalculationError, Executor, result_hashes
from railway_engine.calculations.contracts import validator

from .helpers import analyze_args, append, cell, index, source, uid


def operation(name, data, **params):
    return Executor(None).execute_operation(name, data, {"id": "step", **params})


def test_select_point_keeps_exact_period_missing_reason_and_cell_lineage():
    data = source([
        ("HU", "2024", "99"),
        ("HU", "2025", cell(None, reason="suppressed")),
        ("AT", "2025", cell("12.00", "provisional", raw=["p"])),
    ])
    before = deepcopy(data)
    result = operation("select_point", data, period="2025")
    assert [row["row_id"] for row in result["table"]] == ["s-2", "s-1"]
    assert [row["cells"]["value"]["value"] for row in result["table"]] == ["12.00", None]
    assert result["table"][1]["cells"]["value"]["missing_reason"] == "suppressed"
    assert result["cell_lineage"]["s-2"]["value"] == data.row_lineage["s-2"]
    assert data == before
    validator("schema/execution.schema.json").validate(result)


def test_select_point_materializes_absent_series_without_using_nearest_value():
    result = operation("select_point", source([
        ("HU", "2024", "99"), ("AT", "2025", "12"),
    ]), period="2025")
    row = next(row for row in result["table"] if row["values"]["geo"] == "HU")
    assert row["values"]["period"] == "2025"
    assert row["cells"]["value"]["value"] is None
    assert row["cells"]["value"]["missing_reason"] == "not_observed"
    assert row["evidence_ids"] == []
    assert result["cell_lineage"][row["row_id"]]["value"] == []
    assert any(item["code"] == "ENDPOINT_MISSING" for item in result["diagnostics"])


def test_rank_uses_exact_decimal_competition_ties_and_weakest_population_status():
    data = source([
        ("HU", "2025", "9007199254740993.0000000000001"),
        ("AT", "2025", cell("9007199254740993.0000000000002", "provisional", raw=["p"])),
        ("DE", "2025", cell("9007199254740993.0000000000002", "estimated_publisher", raw=["e"])),
        ("BE", "2025", cell(None, reason="not_yet_published")),
    ])
    result = operation("rank", data, order="desc")
    assert [row["values"]["geo"] for row in result["table"]] == ["AT", "DE", "HU", "BE"]
    assert [row["cells"]["rank"]["value"] for row in result["table"]] == ["1", "1", "3", None]
    for row in result["table"][:3]:
        assert row["cells"]["rank"]["value_status"] == "estimated_publisher"
        assert row["cells"]["rank"]["cell_flags"] == ["derived"]
        assert row["cells"]["rank"]["flags"] == ["e", "p"]
    assert result["table"][0]["cells"]["value"]["value_status"] == "provisional"
    assert result["table"][3]["cells"]["rank"]["missing_reason"] == "not_yet_published"
    assert {edge["record_id"] for edge in result["cell_lineage"]["s-1"]["rank"]} == {
        uid("s-0"), uid("s-1"), uid("s-2"),
    }
    assert result["cell_lineage"]["s-1"]["value"] == data.row_lineage["s-1"]
    assert any(item["code"] == "MIXED_STATUSES" for item in result["diagnostics"])
    validator("schema/execution.schema.json").validate(result)


def test_rank_is_deterministic_under_source_permutation():
    data = source([("HU", "2025", "10"), ("AT", "2025", "10"), ("DE", "2025", "9")])
    first = operation("rank", data, order="asc")
    data.table.reverse()
    second = operation("rank", data, order="asc")
    assert first == second
    assert [row["values"]["geo"] for row in first["table"]] == ["DE", "AT", "HU"]
    assert [row["values"]["rank"] for row in first["table"]] == ["1", "2", "2"]


def test_rank_then_top_n_preserves_metric_and_complete_rank_population_lineage():
    data = source([("HU", "2025", "10"), ("AT", "2025", "10"), ("DE", "2025", "9")])
    ranked = operation("rank", data, order="desc")
    result = operation("top_n", data.with_result(ranked), n=1, field="rank", order="asc")
    assert len(result["table"]) == 1
    assert result["table"][0]["values"]["geo"] == "AT"
    assert result["table"][0]["values"]["value"] == "10"
    assert result["table"][0]["values"]["rank"] == "1"
    assert result["cell_lineage"]["s-1"] == ranked["cell_lineage"]["s-1"]
    assert len(result["cell_lineage"]["s-1"]["rank"]) >= 3
    assert set(result["row_lineage"]) == {"s-1"}
    validator("schema/execution.schema.json").validate(result)


def test_top_n_sorts_decimal_values_and_does_not_promote_missing_rows():
    result = operation("top_n", source([
        ("HU", "2025", "9"), ("AT", "2025", "100"), ("BE", "2025", None),
    ]), n=10, order="desc")
    assert [row["values"]["geo"] for row in result["table"]] == ["AT", "HU"]
    assert result["table"][0]["cells"]["value"]["cell_flags"] == []


@pytest.mark.parametrize("name,params", [
    ("select_point", {"period": "2025-Q1"}),
    ("select_point", {"period": "2025", "nearest": True}),
    ("rank", {"order": "descending"}),
    ("rank", {"field": "geo"}),
    ("rank", {"as": "value"}),
    ("top_n", {"n": True}),
    ("top_n", {"n": 0}),
    ("top_n", {"n": 50001}),
])
def test_operations_reject_invalid_parameters(name, params):
    with pytest.raises(CalculationError):
        operation(name, source([("AT", "2025", "10")]), **params)


@pytest.mark.parametrize("name,params", [("rank", {}), ("top_n", {"n": 1})])
def test_ordering_refuses_multiple_periods_per_series(name, params):
    with pytest.raises(CalculationError) as error:
        operation(name, source(), **params)
    assert error.value.code == "INVALID_ARGUMENT"


def test_rank_refuses_comparing_different_periods_or_partial_groups():
    with pytest.raises(CalculationError) as error:
        operation("rank", source([("HU", "2024", "10"), ("AT", "2025", "20")]))
    assert error.value.code == "INVALID_ARGUMENT"
    with pytest.raises(CalculationError) as error:
        operation("rank", source([("HU", "2025", cell("10", flags=["partial"])), ("AT", "2025", "20")]))
    assert error.value.code == "PARTIAL_ENDPOINT"


def test_run_op_remains_a_three_item_port_for_new_registry_operations():
    data = source([("HU", "2025", "10"), ("AT", "2025", "20")])
    table, lineage, diagnostics = Executor(None).run_op("rank", [data], {"id": "rank", "order": "desc"})
    assert [row["values"]["rank"] for row in table] == ["1", "2"]
    assert set(lineage) == {"s-0", "s-1"}
    assert isinstance(diagnostics, list)


@pytest.mark.parametrize("name,params", [("rank", {}), ("top_n", {"n": 1})])
def test_ordering_caps_population_before_expanding_rank_lineage(name, params):
    data = source([(f"country-{n}", "2025", "10") for n in range(41)])
    with pytest.raises(CalculationError) as error:
        operation(name, data, **params)
    assert error.value.code == "ROW_LIMIT_EXCEEDED"


def test_change_result_chains_to_rank_with_distinct_native_and_derived_lineage(monkeypatch):
    data = source([
        ("AT", "2010", "20"), ("AT", "2023", "30"),
        ("HU", "2010", "10"), ("HU", "2023", "30"),
    ])
    calc = Executor(None)
    # Only the separately integration-tested SQL arithmetic boundary is replaced.
    monkeypatch.setattr(calc._engine, "calculate", lambda *_: [
        ("s-1", "50", ["s-0", "s-1"]), ("s-3", "200", ["s-2", "s-3"]),
    ])
    change = calc.execute_operation("change.pct", data, {"id": "change", **analyze_args()})
    assert {edge["record_id"] for edge in change["cell_lineage"]["s-1"]["value"]} == {uid("s-1")}
    assert {edge["record_id"] for edge in change["cell_lineage"]["s-1"]["percent_change"]} == {uid("s-0"), uid("s-1")}
    ranked = operation("rank", data.with_result(change, value_field="percent_change"))
    assert [row["values"]["geo"] for row in ranked["table"]] == ["HU", "AT"]
    assert {edge["record_id"] for edge in ranked["cell_lineage"]["s-1"]["rank"]} == {
        uid("s-0"), uid("s-1"), uid("s-2"), uid("s-3"),
    }
    assert ranked["cell_lineage"]["s-1"]["value"] == data.row_lineage["s-1"]


def test_index_and_append_rich_results_preserve_original_cell_lineage(monkeypatch):
    data = source()
    calc = Executor(None)
    monkeypatch.setattr(calc._engine, "calculate", lambda *_: [
        ("s-0", "100", ["s-0", "s-0"]), ("s-1", "150", ["s-1", "s-0"]),
    ])
    indexed = calc.execute_operation("rescale.index_base", data, index())
    assert indexed["cell_lineage"]["s-1"]["value"] == data.row_lineage["s-1"]
    assert {edge["record_id"] for edge in indexed["cell_lineage"]["s-1"]["indexed"]} == {uid("s-0"), uid("s-1")}
    other = source([("DE", "2025", "12")], source_id="r")
    monkeypatch.setattr(calc._engine, "append", lambda _: [(0, "s-0"), (0, "s-1"), (1, "r-0")])
    stacked = calc.execute_operation("append", [data, other], append())
    assert stacked["cell_lineage"]["r-0"]["value"] == other.row_lineage["r-0"]
    validator("schema/execution.schema.json").validate(stacked)


def test_cell_lineage_hash_changes_when_only_cell_attribution_changes():
    data = source([("AT", "2025", "10"), ("HU", "2025", "12")])
    ranked = operation("rank", data)
    changed = deepcopy(ranked)
    changed["cell_lineage"]["s-0"]["value"] = deepcopy(data.row_lineage["s-1"])
    assert result_hashes(ranked)["value_hash"] == result_hashes(changed)["value_hash"]
    assert result_hashes(ranked)["lineage_hash"] != result_hashes(changed)["lineage_hash"]


@pytest.mark.parametrize("mutation", ["absent", "empty", "alien"])
def test_cell_lineage_must_cover_values_and_be_retained_in_row_lineage(mutation):
    data = source([("AT", "2025", "10")])
    data.cell_lineage = {"s-0": {"value": deepcopy(data.row_lineage["s-0"])}}
    if mutation == "absent":
        data.cell_lineage["s-0"].clear()
    elif mutation == "empty":
        data.cell_lineage["s-0"]["value"] = []
    else:
        data.cell_lineage["s-0"]["value"][0]["record_id"] = uid("alien")
    with pytest.raises(CalculationError) as error:
        operation("rank", data)
    assert error.value.code == "INVALID_ARGUMENT"
