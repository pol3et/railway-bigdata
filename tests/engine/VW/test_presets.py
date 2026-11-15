import importlib.util
import json
from copy import deepcopy

import pytest

from railway_engine.calculations import CalculationError
from railway_engine.calculations.contracts import validator

from .fixtures import (
    ROOT,
    WIDGET_ID,
    cell,
    column,
    comparison,
    execution,
    source,
    statistics,
)


@pytest.fixture
def api():
    assert importlib.util.find_spec("railway_engine.widgets.presets"), (
        "VW preset compiler missing"
    )
    from railway_engine.widgets import presets

    return presets


def compile_(api, preset="line", src=None, **kw):
    src = src or source()
    return api.compile_view(
        preset, execution(src), src, widget_id=WIDGET_ID, version=3, **kw
    )


def test_five_presets_registered(api):
    assert tuple(api.REGISTRY) == (
        "key_number",
        "line",
        "bar",
        "table",
        "source_comparison",
    )
    for preset in api.REGISTRY:
        src = comparison() if preset == "source_comparison" else source()
        if preset == "key_number":
            src = source(src.table[:1])
        result = compile_(api, preset, src)
        assert result == json.loads(
            (ROOT / f"tests/fixtures/VW/{preset}.json").read_text()
        )
        validator("schema/view.schema.json").validate(result["view"]["ir"])
        validator("schema/view.schema.json#/$defs/RenderTables").validate(
            result["render_tables"]
        )
        for c in result["cells"]:
            validator("schema/cell-view.schema.json").validate(c)


def test_ir_compile_hash_stable(api):
    src = statistics()
    before = deepcopy(src)
    a, b = compile_(api, src=src), compile_(api, src=src)
    assert a == b and len(a["render_hash"]) == 64
    assert src == before
    changed = source()
    changed.table[0]["values"]["value"] = "100.01"
    changed.table[0]["cells"]["value"]["value"] = "100.01"
    assert compile_(api)["render_hash"] != compile_(api, src=changed)["render_hash"]


def test_missing_rows_not_zero(api):
    src = statistics()
    result = compile_(api, src=src)
    main = result["render_tables"]["main"]
    assert len(main) == len(src.table)
    gaps = result["render_tables"]["gaps"]
    hu = [
        r
        for r in gaps
        if r["values"]["geo"] == "HU" and r["values"]["period"] == "2015"
    ]
    assert hu[0]["cells"]["value"]["value"] is None
    assert hu[0]["cells"]["value"]["missing_reason"] == "not_observed"
    assert all(r["values"]["value"] is None for r in gaps)
    broken = source()
    broken.table[1]["cells"]["value"] = cell(None, reason="not_observed")
    broken.table[1]["values"]["value"] = None
    assert compile_(api, src=broken)["render_tables"]["bands"] == []


def test_all_closed_markers_have_encoding(api):
    from railway_engine.calculations.contracts import _schemas

    schemas, _ = _schemas()
    defs = schemas["https://railway.invalid/contracts/schema/value.schema.json"][
        "$defs"
    ]
    terms = set(
        defs["ValueStatus"]["enum"]
        + defs["MissingReason"]["enum"]
        + defs["CellFlag"]["enum"]
    )
    assert set(api.MARKERS) == terms
    for term in defs["MissingReason"]["enum"]:
        src = source()
        src.table[1]["cells"]["value"] = cell(None, reason=term)
        src.table[1]["values"]["value"] = None
        packet = compile_(api, src=src)
        assert bool(packet["render_tables"]["gaps"]) == (
            term not in ("outside_span", "not_applicable")
        )
        assert packet["cells"][1]["display"]


def test_publisher_estimate_not_chart_approximation(api):
    src = source()
    src.table[0]["cells"]["value"] = cell("100", "estimated_publisher")
    packet = compile_(api, src=src)
    assert "≈" not in packet["cells"][0]["display"]
    assert api.MARKERS["estimated_publisher"]["symbol"] == "e"
    assert api.MARKERS["estimated_chart_read"]["symbol"] == "≈"


def test_key_number_requires_explicit_single_row(api):
    with pytest.raises(CalculationError, match="exactly one"):
        compile_(api, "key_number")
    assert (
        compile_(api, "key_number", source(source().table[:1]))["view"]["preset"]
        == "key_number"
    )


def test_key_number_uses_the_explicit_measure_slot(api):
    src = source(source().table[:1])
    src.columns.append(column("alternate", "decimal", unit_code="km"))
    src.table[0]["values"]["alternate"] = "17"
    src.table[0]["cells"]["alternate"] = cell("17")
    result = compile_(api, "key_number", src, slots={"value": "alternate"})
    row = result["render_tables"]["main"][0]
    assert row["values"]["_vw_column"] == "alternate"
    assert row["values"]["_vw_display"] == "17"
    assert row["values"]["_vw_unit"] == "km"


def test_decimal_values_require_a_closed_cell_status(api):
    src = source()
    del src.table[0]["cells"]["value"]
    for preset in ("table", "line", "bar"):
        with pytest.raises(CalculationError, match="cell status"):
            compile_(api, preset, src)


def test_auto_chooser_and_hard_requirements(api):
    assert compile_(api, "auto", comparison())["view"]["preset"] == "source_comparison"
    assert compile_(api, "auto")["view"]["preset"] == "line"
    assert (
        compile_(api, "auto", source(source().table[:2]))["view"]["preset"] == "table"
    )
    with pytest.raises(CalculationError):
        compile_(api, "line", source(source().table[:2]))
    with pytest.raises(CalculationError):
        compile_(api, "source_comparison")


def test_clients_cannot_supply_ir_or_deferred_slots(api):
    for slots in (
        {"ir": {}},
        {"compare_by": "publisher"},
        {"status_styling": False},
        {"facet": "geo"},
    ):
        with pytest.raises(CalculationError):
            compile_(api, slots=slots)


def test_duplicate_role_cells_and_unverified_text_numbers_refused(api):
    src = comparison()
    src.table.append(dict(deepcopy(src.table[0]), row_id="duplicate"))
    with pytest.raises(CalculationError):
        compile_(api, "source_comparison", src)
    src = source(source().table[:1])
    with pytest.raises(CalculationError):
        compile_(
            api,
            "key_number",
            src,
            cell_metadata={"r0": {"value": {"strength": "ocr_read"}}},
        )


def test_partial_coverage_floor_and_exact_decimal_display(api):
    src = source(source().table[:1])
    src.table[0]["cells"]["value"] = cell("9007199254740993.54", flags=["partial"])
    src.table[0]["values"]["value"] = "9007199254740993.54"
    cov = {
        "scope": "group",
        "observed": 2,
        "expected": 3,
        "fraction": "0.666666666667",
        "weight_fraction": None,
        "missing_members": ["C"],
        "not_applicable_members": [],
        "observed_periods": 1,
        "expected_periods": 1,
        "method": "count",
        "floor": "2/3",
    }
    packet = compile_(
        api, "key_number", src, cell_metadata={"r0": {"value": {"coverage": cov}}}
    )
    assert packet["cells"][0]["display"] == "9007199254740993.54"
    assert packet["cells"][0]["coverage"] == cov
    assert (
        "reporting members" in packet["render_tables"]["main"][0]["values"]["_vw_label"]
    )
    cov["observed"] = 1
    packet = compile_(
        api, "key_number", src, cell_metadata={"r0": {"value": {"coverage": cov}}}
    )
    assert packet["cells"][0]["value"] is None
    assert packet["cells"][0]["missing_reason"] == "below_coverage_floor"


def test_break_does_not_split_line_and_destination_status_styles_segment(api):
    src = source()
    src.table[1]["cells"]["value"] = cell("125", "estimated_publisher", flags=["break"])
    packet = compile_(api, src=src)
    segments = packet["render_tables"]["bands"]
    assert len(segments) == 4
    assert segments[0]["values"]["_vw_segment_status"] == "estimated_publisher"


def test_table_quote_cells_preserve_text_and_source(api):
    src = comparison()
    packet = compile_(api, "table", src)
    assert any(layer["mark"] == "quote" for layer in packet["view"]["ir"]["layers"])
    assert (
        packet["render_tables"]["main"][0]["values"]["statement"]
        == src.table[0]["values"]["statement"]
    )


def test_sparse_periods_and_duplicate_coordinates_never_join(api):
    src = source()
    src.table[1]["values"]["period"] = "2013"
    src.table[2]["values"]["period"] = "2014"
    with pytest.raises(CalculationError, match="complete period grid"):
        compile_(api, src=src)
    src = source()
    duplicate = deepcopy(src.table[1])
    duplicate["row_id"] = "other"
    src.table.append(duplicate)
    with pytest.raises(CalculationError, match="one row"):
        compile_(api, src=src)


def test_cell_and_value_disagreement_is_refused(api):
    src = source()
    src.table[0]["values"]["value"] = "999"
    with pytest.raises(CalculationError):
        compile_(api, "table", src)


def test_chart_read_requires_uncertainty_and_uses_exact_server_endpoints(api):
    src = source()
    src.table[1]["cells"]["value"] = cell("125", "estimated_chart_read")
    with pytest.raises(CalculationError, match="uncertainty"):
        compile_(api, src=src)
    packet = compile_(
        api,
        src=src,
        cell_metadata={
            "r1": {
                "value": {
                    "uncertainty": {
                        "abs": "0.125",
                        "rel_to_axis_max": "0.001",
                        "basis": "synthetic test",
                    },
                    "value_origin": "drawing_estimate",
                }
            }
        },
    )
    row = packet["render_tables"]["main"][1]
    assert row["values"]["_vw_low"] == "124.875"
    assert row["values"]["_vw_high"] == "125.125"


def test_identity_is_required_for_selection_binding(api):
    src = source()
    with pytest.raises(CalculationError):
        api.compile_view("line", execution(src), src, widget_id="unbound", version=0)


def test_callout_names_its_group(api):
    src = source()
    src.table[1]["cells"]["value"] = cell("125", "estimated_publisher")
    note = {
        "id": "note",
        "kind": "status_callout",
        "axis": None,
        "value": None,
        "value_end": None,
        "text": None,
        "status": "estimated",
        "row_ids": [],
        "evidence_ids": [],
        "created_by": "agent",
    }
    packet = compile_(api, src=src, annotations=[note])
    text = packet["render_tables"]["annotations"][0]["values"]["_vw_text"]
    assert "Publisher estimate" in text and "Austria" in text and "2011" in text
