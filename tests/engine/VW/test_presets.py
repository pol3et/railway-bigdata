from copy import deepcopy
import importlib.util

import pytest

from railway_engine.calculations import CalculationError
from railway_engine.calculations.contracts import validator
from .fixtures import WIDGET_ID, cell, source, execution, statistics, comparison


@pytest.fixture
def api():
    assert importlib.util.find_spec("railway_engine.widgets.presets"), "VW preset compiler missing"
    from railway_engine.widgets import presets
    return presets


def compile_(api, preset="line", src=None, **kw):
    src = src or source()
    return api.compile_view(preset, execution(src), src, widget_id=WIDGET_ID, version=3, **kw)


def test_five_presets_registered(api):
    assert tuple(api.REGISTRY) == ("key_number", "line", "bar", "table", "source_comparison")
    for preset in api.REGISTRY:
        src = comparison() if preset == "source_comparison" else source()
        if preset == "key_number":
            src = source(src.table[:1])
        result = compile_(api, preset, src)
        validator("schema/view.schema.json").validate(result["view"]["ir"])
        validator("schema/view.schema.json#/$defs/RenderTables").validate(result["render_tables"])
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
    hu = [r for r in gaps if r["values"]["geo"] == "HU" and r["values"]["period"] == "2015"]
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
    defs = schemas["https://railway.invalid/contracts/schema/value.schema.json"]["$defs"]
    terms = set(defs["ValueStatus"]["enum"] + defs["MissingReason"]["enum"] + defs["CellFlag"]["enum"])
    assert set(api.MARKERS) == terms
    for term in defs["MissingReason"]["enum"]:
        src = source()
        src.table[1]["cells"]["value"] = cell(None, reason=term)
        src.table[1]["values"]["value"] = None
        packet = compile_(api, src=src)
        assert bool(packet["render_tables"]["gaps"]) == (term not in ("outside_span", "not_applicable"))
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
    assert compile_(api, "key_number", source(source().table[:1]))["view"]["preset"] == "key_number"


def test_auto_chooser_and_hard_requirements(api):
    assert compile_(api, "auto", comparison())["view"]["preset"] == "source_comparison"
    assert compile_(api, "auto")["view"]["preset"] == "line"
    assert compile_(api, "auto", source(source().table[:2]))["view"]["preset"] == "table"
    with pytest.raises(CalculationError):
        compile_(api, "line", source(source().table[:2]))
    with pytest.raises(CalculationError):
        compile_(api, "source_comparison")


def test_clients_cannot_supply_ir_or_deferred_slots(api):
    for slots in ({"ir": {}}, {"compare_by": "publisher"}, {"status_styling": False}, {"facet": "geo"}):
        with pytest.raises(CalculationError):
            compile_(api, slots=slots)


def test_duplicate_role_cells_and_unverified_text_numbers_refused(api):
    src = comparison()
    src.table.append(dict(deepcopy(src.table[0]), row_id="duplicate"))
    with pytest.raises(CalculationError):
        compile_(api, "source_comparison", src)
    src = source(source().table[:1])
    with pytest.raises(CalculationError):
        compile_(api, "key_number", src, cell_metadata={"r0": {"value": {"strength": "ocr_read"}}})


def test_partial_coverage_floor_and_exact_decimal_display(api):
    src = source(source().table[:1])
    src.table[0]["cells"]["value"] = cell("9007199254740993.54", flags=["partial"])
    src.table[0]["values"]["value"] = "9007199254740993.54"
    cov = dict(scope="group", observed=2, expected=3, fraction="0.666666666667", weight_fraction=None,
               missing_members=["C"], not_applicable_members=[], observed_periods=1, expected_periods=1,
               method="count", floor="2/3")
    packet = compile_(api, "key_number", src, cell_metadata={"r0": {"value": {"coverage": cov}}})
    assert packet["cells"][0]["display"] == "9007199254740993.54"
    assert packet["cells"][0]["coverage"] == cov
    cov["observed"] = 1
    packet = compile_(api, "key_number", src, cell_metadata={"r0": {"value": {"coverage": cov}}})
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
    assert packet["render_tables"]["main"][0]["values"]["statement"] == src.table[0]["values"]["statement"]
