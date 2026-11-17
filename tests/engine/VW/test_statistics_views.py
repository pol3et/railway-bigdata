"""Statistics view regressions over synthetic, fully typed execution rows."""

from copy import deepcopy

import pytest

from railway_engine.widgets.presets import compile_view
from railway_engine.widgets.versions.projection import project

from .fixtures import WIDGET_ID, cell, column, execution, source


def cross_section():
    return source([
        {"row_id": geo, "values": {"geo": geo, "period": "2025", "value": value},
         "cells": {"value": cell(value, reason="not_observed" if value is None else None)},
         "evidence_ids": []}
        for geo, value in [("AT", "2"), ("BE", None), ("HU", "10"), ("CZ", "2")]
    ])


@pytest.mark.parametrize("preset", ["bar", "table"])
def test_native_cross_section_sorted_exactly_missing_last_without_mutating_source(preset):
    src = cross_section()
    before = deepcopy(src)
    packet = compile_view(preset, execution(src), src, widget_id=WIDGET_ID, version=1)
    assert [row["row_id"] for row in packet["render_tables"]["main"]] == ["HU", "AT", "CZ", "BE"]
    assert src == before
    assert packet["render_tables"]["main"][-1]["cells"]["value"]["missing_reason"] == "not_observed"
    if preset == "bar":
        assert packet["view"]["slots"]["x"] == "geo"
        assert packet["view"]["ir"]["scales"]["x"]["domain"] == ["HU", "AT", "CZ", "BE"]


@pytest.mark.parametrize("preset", ["bar", "table"])
def test_explicit_rank_order_is_preserved_for_ascending_or_transformed_ranking(preset):
    src = cross_section()
    src.columns.append(column("rank", "decimal"))
    for rank, row in enumerate(src.table, 1):
        row["values"]["rank"] = str(rank)
        row["cells"]["rank"] = cell(str(rank))
    packet = compile_view(preset, execution(src), src, widget_id=WIDGET_ID, version=1)
    assert [row["row_id"] for row in packet["render_tables"]["main"]] == ["AT", "BE", "HU", "CZ"]
    if preset == "bar":
        assert packet["view"]["ir"]["scales"]["x"]["domain"] == ["AT", "BE", "HU", "CZ"]


def test_saved_bar_projection_uses_country_category_for_single_period():
    src = cross_section()
    view = project("bar", execution(src), src)
    assert view["slots"]["x"] == "geo"
    packet = compile_view("bar", execution(src), src, widget_id=WIDGET_ID, version=1, slots=view["slots"])
    assert packet["view"]["slots"]["x"] == "geo"


def test_native_order_uses_exact_decimal_precision():
    src = cross_section()
    for row, value in zip(src.table[:2], ("1.00000000000000000000000000001", "1.00000000000000000000000000002")):
        row["values"]["value"] = value
        row["cells"]["value"] = cell(value)
    src.table = src.table[:2]
    packet = compile_view("table", execution(src), src, widget_id=WIDGET_ID, version=1)
    assert [row["row_id"] for row in packet["render_tables"]["main"]] == ["BE", "AT"]


def test_two_period_multi_country_series_is_a_line_with_all_cells():
    rows = []
    for geo in ("AT", "HU"):
        for period in ("2024", "2025"):
            rows.append({"row_id": geo + period, "values": {"geo": geo, "period": period, "value": "3"},
                         "cells": {"value": cell("3")}, "evidence_ids": []})
    src = source(rows)
    packet = compile_view("auto", execution(src), src, widget_id=WIDGET_ID, version=1)
    assert packet["view"]["preset"] == "line"
    assert len(packet["render_tables"]["main"]) == 4


def test_forty_countries_are_all_drawn_and_selectable():
    src = source([
        {"row_id": f"country-{i}", "values": {"geo": f"XX{i:02}", "period": "2025", "value": str(i)},
         "cells": {"value": cell(str(i))}, "evidence_ids": []}
        for i in range(40)
    ])
    packet = compile_view("bar", execution(src), src, widget_id=WIDGET_ID, version=1)
    assert packet["view"]["slots"]["x"] == "geo"
    assert len(packet["view"]["ir"]["scales"]["x"]["domain"]) == 40
    assert len(packet["cells"]) == 40
    assert {row["values"]["_vw_row_id"] for row in packet["render_tables"]["main"]} == {row["row_id"] for row in src.table}
