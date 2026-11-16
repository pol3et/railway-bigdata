"""Synthetic display summaries retain V's exact decimal results."""
from copy import deepcopy
from uuid import NAMESPACE_URL, uuid5

import pytest

from railway_engine.calculations import Executor
from railway_engine.widgets.presets import compile_view
from .fixtures import WIDGET_ID, cell, execution, source


def summary_source(values, *, frequency="A", periods=None):
    periods = periods or [str(2004 + i) for i in range(len(values))]
    src = source([
        {"row_id": f"r{i}", "values": {"geo": "AT", "period": period, "value": value},
         "cells": {"value": cell(value, reason="not_observed" if value is None else None)},
         "evidence_ids": []}
        for i, (period, value) in enumerate(zip(periods, values))
    ])
    src.frequency = frequency
    src.columns[-1]["unit_code"] = "THS_T"
    src.row_lineage = {
        row["row_id"]: [{"record_id": str(uuid5(NAMESPACE_URL, "human-text/" + row["row_id"])),
                         "role": "value", "step_id": None, "decision_id": None}]
        for row in src.table
    }
    return src


def compile_summary(src, connection):
    summary = Executor(connection).summary(
        src, from_period=src.table[0]["values"]["period"],
        to_period=src.table[-1]["values"]["period"],
    )
    preset = "line" if len(src.table) >= 3 else "table"
    packet = compile_view(preset, execution(src), src, widget_id=WIDGET_ID, version=1, summary=summary)
    return packet["render_tables"]["annotations"][0]["values"], summary


@pytest.mark.parametrize("gap", [False, True])
def test_full_and_partial_summary_fields_and_text(connection, gap):
    values = ["92930"] * 21 + ["96162"]
    if gap:
        values[10] = None
    src = summary_source(values)
    before = deepcopy(src)
    fields, summary = compile_summary(src, connection)
    expected = {
        "_vw_series_label": "Austria", "_vw_first_period": "2004", "_vw_last_period": "2025",
        "_vw_first_value": "92930", "_vw_last_value": "96162", "_vw_difference": "3232",
        "_vw_percent_change": summary["percent_change"]["rows"][0]["cells"]["percent_change"]["value"],
        "_vw_observed": 21 if gap else 22, "_vw_expected": 22,
        "_vw_unit_code": "THS_T", "_vw_unit_label": "thousand tonnes", "_vw_frequency": "A",
    }
    assert {key: fields.get(key) for key in expected} == expected
    coverage = "21 of 22 years observed; 1 missing." if gap else "All 22 years observed."
    assert fields["_vw_text"] == (
        "Austria: From 92,930 thousand tonnes in 2004 to 96,162 in 2025: +3,232 (+3.5%). " + coverage
    )
    assert src == before


@pytest.mark.parametrize("values,change", [
    (["1000.125", "999.875"], "-0.25 (-0.0%)"),
    (["0", "1234"], "+1,234 (percentage unavailable)"),
    (["1250", "1000"], "-250 (-20.0%)"),
    (["1000", "1000"], "+0 (+0.0%)"),
])
def test_signed_changes_and_zero_base(connection, values, change):
    fields, _ = compile_summary(summary_source(values), connection)
    assert f": {change}." in fields["_vw_text"]
    assert fields["_vw_first_value"] == values[0]
    assert fields["_vw_last_value"] == values[-1]


def test_missing_endpoint_retains_null_and_refusal(connection):
    fields, _ = compile_summary(summary_source([None, "1234"]), connection)
    assert fields["_vw_first_value"] is None
    assert fields["_vw_difference"] is None and fields["_vw_percent_change"] is None
    assert "Change unavailable:" in fields["_vw_text"]
    assert "1 of 2 years observed; 1 missing." in fields["_vw_text"]
