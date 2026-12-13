"""Real merged VW compilation must precede publication of any widget success."""
from tests.engine.PA.helpers import approved_call


from copy import deepcopy
from uuid import uuid4

import pytest

from railway_engine.calculations.contracts import validator

from .fixtures import col


def render(server, h, handle, preset="line"):
    return approved_call(server,
        "render_widget",
        {"handle": handle, "preset": preset, "title": None},
        h.ctx(None),
    )


def test_real_vw_materialization_is_pinned_and_does_not_rewrite_w(server, h):
    handle = h.source([("C", "2010", "20"), ("C", "2011", None), ("C", "2012", "30")])
    first = render(server, h, handle)
    assert first["ok"], first
    wid = first["data"]["widget_id"]
    saved = h.store.read_widget(h.context, wid, 1)
    full = server.read(h.context, wid, 1)
    assert "presentation" in full, "TW must use the real VW materializer"
    packet = full["presentation"]
    assert packet["view"]["preset"] == "line"
    validator("schema/view.schema.json").validate(packet["view"]["ir"])
    validator("schema/view.schema.json#/$defs/RenderTables").validate(
        packet["render_tables"]
    )
    main = packet["render_tables"]["main"]
    assert len(main) == 3
    assert main[1]["cells"]["value"]["value"] is None
    assert main[1]["cells"]["value"]["missing_reason"] == "not_observed"
    assert all(
        r["values"]["_vw_widget_id"] == wid
        and r["values"]["_vw_version"] == 1
        and r["values"]["_vw_render_hash"] == packet["render_hash"]
        for r in main
    )
    assert len(packet["cells"][0]["citations"]) == 1
    assert server.read(h.context, wid, 1)["presentation"] == packet
    changed = server.control(
        h.ctx(1, control=True), wid, kind="view", preset="table", base_period=None
    )
    assert changed["ok"] and changed["presentation"]["view"]["preset"] == "table", (
        changed
    )
    assert changed["presentation"]["render_hash"] != packet["render_hash"]
    assert h.store.read_widget(h.context, wid, 1) == saved
    assert server.read(h.context, wid, 1)["presentation"] == packet


def test_real_vw_guard_failure_never_commits_incompatible_view(server, h):
    handle = h.source([("C", "2010", "20"), ("C", "2011", "30")])
    counts = h.counts()
    bad = render(server, h, handle)
    assert not bad["ok"] and bad["code"] == "VIEW_INCOMPATIBLE", bad
    assert h.counts() == counts
    first = render(server, h, handle, preset="table")
    assert first["ok"], first
    counts = h.counts()
    result = server.control(
        h.ctx(1, control=True),
        first["data"]["widget_id"],
        kind="view",
        preset="line",
        base_period=None,
    )
    assert not result["ok"] and result["code"] == "VIEW_INCOMPATIBLE", result
    assert h.counts() == counts


def test_auto_uses_real_vw_choice_for_a_short_series(server, h):
    handle = h.source([("C", "2010", "20"), ("C", "2011", "30")])
    ctx = h.ctx(None)
    args = {"handle": handle, "preset": "auto", "title": None}
    result = approved_call(server, "render_widget", args, ctx)
    assert result["ok"] and result["data"]["preset"] == "table", result
    counts = h.counts()
    assert approved_call(server, "render_widget", args, ctx) == result
    assert h.counts() == counts
    assert args["preset"] == "auto"


def test_statement_role_snapshot_uses_real_comparison_compiler(server, h):
    rows = [
        {
            "row_id": str(uuid4()),
            "values": {
                "subject": "Synthetic opening",
                "statement_role": role,
                "quote": quote,
            },
            "cells": {},
            "evidence_ids": [],
        }
        for role, quote in [
            ("promise", "Planned service."),
            ("outcome", "Service began."),
        ]
    ]
    payload = {
        "kind": "record_detail",
        "normalised_args": {},
        "source_time_basis": "captured",
        "engine_version": "synthetic/1",
        "columns": [col("subject"), col("statement_role"), col("quote")],
        "status": "success",
        "output": rows,
        "row_count": 2,
        "coverage": {},
        "warnings": [],
        "catalog_refs": [],
        "render_tables": {},
    }
    before = deepcopy(payload)
    handle = h.store.save_result(
        h.context | {"idempotency_key": str(uuid4())}, payload, []
    )["handle"]
    result = render(server, h, handle, preset="source_comparison")
    assert result["ok"], result
    full = server.read(h.context, result["data"]["widget_id"], 1)
    assert "presentation" in full, "TW must materialize the real role comparison"
    assert full["presentation"]["view"]["slots"]["label"] == "subject"
    assert full["presentation"]["view"]["slots"]["compare_by"] == "statement_role"
    assert payload == before


@pytest.mark.parametrize("preset", ["key_number", "bar", "table"])
def test_other_cut_views_use_real_materialization(server, h, preset):
    points = (
        [("C", "2010", "20")]
        if preset == "key_number"
        else [("C", "2010", "20"), ("C", "2011", "25"), ("C", "2012", "30")]
    )
    result = render(server, h, h.source(points), preset=preset)
    assert result["ok"], result
    full = server.read(h.context, result["data"]["widget_id"], 1)
    assert full["presentation"]["view"]["preset"] == preset
    assert full["presentation"]["render_hash"]
    assert all(
        row["values"]["_vw_version"] == 1
        for row in full["presentation"]["render_tables"]["main"]
    )
