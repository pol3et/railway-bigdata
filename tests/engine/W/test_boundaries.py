"""Provider boundaries that simple one-turn tests cannot catch."""
from tests.engine.PA.helpers import approved_call


from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier, Event
from uuid import uuid4

import psycopg
import pytest
from .helpers import Harness, annotation, col, create, followup, rescale
from psycopg import sql

from railway_engine.calculations.contracts import validator


def test_full_step_usages_survive_normalized_lineage(service, h):
    first = create(service, h)
    wid = first["spec"]["id"]
    second = approved_call(service, "step_rescale", rescale(wid), h.ctx(1))
    third = approved_call(service, "step_rescale", rescale(wid, base_period="2015"), h.ctx(2))
    assert third["ok"], third
    saved = h.store.read_result(h.context, third["handle"])
    assert saved["render_tables"]["execution"] == third["execution"]
    row = third["execution"]["table"][2]
    usages = third["execution"]["row_lineage"][row["row_id"]]
    assert {s["id"] for s in third["spec"]["steps"]} <= {x["step_id"] for x in usages}
    edges = h.store.result_lineage(h.context, third["handle"])
    keys = [
        (x["output_row_key"], x["output_column"], x["input_record_id"], x["role"])
        for x in edges
    ]
    assert len(keys) == len(set(keys))
    assert {x["record_id"] for x in usages} == {
        x["input_record_id"] for x in edges if x["output_row_key"] == row["row_id"]
    }
    explanation = service.explain(
        h.context, wid, 3, row["row_id"], third["spec"]["view"]["slots"]["y"]
    )
    assert explanation["inputs"] == usages
    assert second["version"]["spec_hash"] != third["version"]["spec_hash"]


def generic_result(h, *, rows=2, comparison=False):
    columns = [col("quote")]
    if comparison:
        columns.append(col("statement_role"))
    data = [
        {
            "row_id": str(n),
            "values": {"quote": "Synthetic passage"}
            | (
                {"statement_role": "promise" if n == 0 else "outcome"}
                if comparison
                else {}
            ),
            "cells": {},
            "evidence_ids": [],
        }
        for n in range(rows)
    ]
    return h.store.save_result(
        h.context | {"idempotency_key": str(uuid4())},
        {
            "kind": "record_detail",
            "normalised_args": {},
            "source_time_basis": "captured",
            "engine_version": "test/1",
            "status": "success",
            "output": data,
            "row_count": len(data),
            "columns": columns,
            "render_tables": {"row_lineage": {r["row_id"]: [] for r in data}},
        },
        [],
    )["handle"]


def test_source_comparison_and_passage_table_need_no_numeric_executor(service, h):
    comparison = create(
        service, h, "source_comparison", generic_result(h, comparison=True)
    )
    assert comparison["ok"], comparison
    assert comparison["spec"]["view"]["slots"]["compare_by"] == "statement_role"
    assert [
        r["values"]["statement_role"] for r in comparison["execution"]["table"]
    ] == ["promise", "outcome"]
    table = create(service, h, "table", generic_result(h))
    assert (
        table["ok"]
        and table["execution"]["table"][0]["values"]["quote"] == "Synthetic passage"
    )
    assert table["spec"]["steps"] == []


def test_all_pages_are_saved(service, h):
    result = create(service, h, "table", generic_result(h, rows=10003))
    assert result["ok"], result
    assert len(result["execution"]["table"]) == 10003
    reopened = service.read(h.context, result["spec"]["id"])
    assert reopened == result


def test_repair_is_complete_and_can_be_executed(service, h):
    first = create(service, h)
    args = rescale(first["spec"]["id"], field="misspelling")
    failed = approved_call(service, "step_rescale", args, h.ctx(1))
    assert failed["code"] == "COLUMN_NOT_AT_POSITION"
    assert failed["repair"] is not None
    validator("schema/model.schema.json#/$defs/ToolCall").validate(failed["repair"])
    repaired = approved_call(service,
        failed["repair"]["tool"], failed["repair"]["arguments"], h.ctx(1)
    )
    assert repaired["ok"] and repaired["version"]["version"] == 2


def test_missing_base_offers_real_usable_periods(service, h):
    first = create(service, h)
    failed = approved_call(service,
        "step_rescale", rescale(first["spec"]["id"], base_period="2000"), h.ctx(1)
    )
    assert failed["ask"] is not None
    assert {
        o["call"]["arguments"]["base_period"] for o in failed["ask"]["options"]
    } == {"2010", "2015", "2023"}
    validator("schema/widget-error.schema.json").validate(failed)


def test_view_metadata_uses_requested_scale(service, h):
    first = create(service, h)
    result = approved_call(service,
        "step_rescale", rescale(first["spec"]["id"], scale="1"), h.ctx(1)
    )
    assert result["spec"]["view"]["ir"]["axes"]["y"]["title"] == "index, 2010 = 1"
    assert result["spec"]["annotations"][0]["value"] == "1"


def test_rendering_execution_handle_keeps_visible_measure(service, h):
    first = create(service, h)
    indexed = approved_call(service, "step_rescale", rescale(first["spec"]["id"]), h.ctx(1))
    rendered = create(service, h, handle=indexed["handle"])
    field = rendered["spec"]["view"]["slots"]["y"]
    assert [r["values"][field] for r in rendered["execution"]["table"]] == [
        "100",
        "125",
        "150",
    ]


def test_turn_undo_does_not_masquerade_as_control_undo(service, h):
    versions = followup(service, h)
    wid = versions[0]["spec"]["id"]
    service.control(
        h.ctx(4, control=True), wid, kind="view", preset="table", base_period=None
    )
    before = h.counts()
    refused = service.undo(h.ctx(5, control=True, origin="undo"), wid, "turn")
    assert refused.get("code") == "DEPENDENT_ITEMS"
    assert h.counts() == before


def test_only_existing_function_grants_are_required(service, h):
    role = "w_client_" + uuid4().hex
    h.conn.execute(
        sql.SQL("CREATE ROLE {} NOLOGIN INHERIT").format(sql.Identifier(role))
    )
    h.conn.execute(
        sql.SQL(
            "GRANT rail_step_runner,rail_widget_writer TO {} WITH INHERIT TRUE"
        ).format(sql.Identifier(role))
    )
    create_ctx = h.ctx(None, control=True, origin="template")
    edit_ctx = h.ctx(1)
    h.conn.execute(sql.SQL("SET LOCAL ROLE {}").format(sql.Identifier(role)))
    try:
        args = {"handle": h.left, "preset": "line", "title": None}
        first = service.call("render_widget", args, create_ctx)
        assert first["ok"], first
        assert service.call("render_widget", args, create_ctx) == first
        second = service.call("step_rescale", rescale(first["spec"]["id"]), edit_ctx)
        assert second["code"] == "APPROVAL_REQUIRED", second
        assert service.read(h.context, first["spec"]["id"])["version"]["version"] == 1
        with pytest.raises(psycopg.errors.InsufficientPrivilege), h.conn.transaction():
            h.conn.execute("SELECT * FROM serve.widget_version")
    finally:
        h.conn.execute("RESET ROLE")


def test_two_sessions_cannot_commit_one_base_twice(database_url):
    from railway_engine.widgets.versions import WidgetVersions

    with psycopg.connect(database_url, autocommit=True) as conn:
        h = Harness(conn)
        first = create(WidgetVersions(conn), h, handle=h.right)
        wid = first["spec"]["id"]
        contexts = [h.ctx(1), h.ctx(1)]
    barrier = Barrier(2)

    def worker(ctx):
        with psycopg.connect(database_url, autocommit=True) as conn:
            barrier.wait(timeout=10)
            return approved_call(WidgetVersions(conn), "widget_annotate", annotation(wid, kind="status_callout", status="estimated"), ctx)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(worker, contexts))
    assert sorted(r.get("code", "ok") for r in results) == ["STALE_VERSION", "ok"]
    with psycopg.connect(database_url, autocommit=True) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM serve.widget_version WHERE widget_id=%s", (wid,)
            ).fetchone()[0]
            == 2
        )


def test_concurrent_create_retry_recovers_same_commit(database_url):
    from railway_engine.widgets.versions import WidgetVersions

    with psycopg.connect(database_url, autocommit=True) as conn:
        h = Harness(conn)
        ctx = h.ctx(None, control=True, origin="template")
        args = {"handle": h.left, "preset": "line", "title": None}
    barrier = Barrier(2)

    def worker(_):
        with psycopg.connect(database_url, autocommit=True) as conn:
            barrier.wait(timeout=10)
            return WidgetVersions(conn).call("render_widget", args, ctx)

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = list(pool.map(worker, range(2)))
    assert a == b and a["ok"]


def test_killed_publication_rolls_back_result_and_can_retry(database_url):
    from railway_engine.widgets.versions import WidgetVersions

    with psycopg.connect(database_url, autocommit=True) as conn:
        h = Harness(conn)
        first = create(WidgetVersions(conn), h)
        wid = first["spec"]["id"]
        ctx = h.ctx(1)
    ready, release = Event(), Event()
    backend = []

    def worker():
        with psycopg.connect(database_url, autocommit=True) as conn:
            backend.append(conn.info.backend_pid)
            service = WidgetVersions(conn)
            original = service.store.append_widget_version

            def paused(*a, **kw):
                ready.set()
                assert release.wait(10)
                return original(*a, **kw)

            service.store.append_widget_version = paused
            return approved_call(service, "step_rescale", rescale(wid), ctx)

    with ThreadPoolExecutor(max_workers=1) as pool:
        future = pool.submit(worker)
        assert ready.wait(10)
        try:
            with psycopg.connect(database_url, autocommit=True) as conn:
                conn.execute("SELECT pg_terminate_backend(%s)", (backend[0],))
        finally:
            release.set()
        with pytest.raises(psycopg.OperationalError):
            future.result(timeout=10)
    with psycopg.connect(database_url, autocommit=True) as conn:
        assert (
            conn.execute(
                "SELECT count(*) FROM serve.widget_version WHERE widget_id=%s", (wid,)
            ).fetchone()[0]
            == 1
        )
        service = WidgetVersions(conn)
        result = approved_call(service, "step_rescale", rescale(wid), ctx)
        assert result["ok"] and result["version"]["version"] == 2


def test_foreign_conversation_cannot_read_widget_or_result(service, h):
    result = create(service, h)
    foreign = deepcopy(h.context)
    foreign["conversation_id"] = str(h.store.create_conversation(h.context, "Another"))
    assert service.read(foreign, result["spec"]["id"])["code"] == "SCOPE_MISMATCH"
    assert (
        approved_call(service,
            "render_widget",
            {"handle": result["handle"], "preset": "line", "title": None},
            foreign | {"origin": "template"},
        )["code"]
        == "SCOPE_MISMATCH"
    )


def test_normalized_index_uses_latest_consuming_step(service, h):
    """Choose IDs whose lexical order disagrees with execution order."""
    first = create(service, h)
    wid = first["spec"]["id"]
    contexts = [h.ctx(1) for _ in range(2)]
    contexts.sort(key=service._edit_id, reverse=True)
    earlier = approved_call(service, "step_rescale", rescale(wid), contexts[0])
    later_ctx = contexts[1] | {"base_version": 2}
    later = approved_call(service, "step_rescale", rescale(wid, base_period="2015"), later_ctx)
    assert earlier["ok"] and later["ok"]
    last_step = later["spec"]["steps"][-1]["id"]
    row = later["execution"]["table"][2]
    edges = h.store.result_lineage(h.context, later["handle"])
    value_edge = next(
        x
        for x in edges
        if x["output_row_key"] == row["row_id"]
        and x["input_record_id"] == row["row_id"]
        and x["role"] == "value"
    )
    assert value_edge["step_id"] == last_step


def test_generic_duplicate_row_ids_are_refused(service, h):
    handle = generic_result(h)
    original = h.store.read_result(h.context, handle)
    rows = deepcopy(original["data"])
    rows[1]["row_id"] = rows[0]["row_id"]
    payload = {
        "kind": "record_detail",
        "normalised_args": {},
        "source_time_basis": "captured",
        "engine_version": "test/1",
        "status": "success",
        "output": rows,
        "row_count": 2,
        "columns": original["columns"],
        "render_tables": {"row_lineage": {rows[0]["row_id"]: []}},
    }
    bad = h.store.save_result(
        h.context | {"idempotency_key": str(uuid4())}, payload, []
    )["handle"]
    before = h.counts()
    failed = create(service, h, "table", bad)
    assert failed.get("code") == "DUPLICATE_KEYS"
    assert h.counts() == before


def test_replay_reexecutes_data_and_metadata_hashes(service, h):
    import hashlib
    import json

    from railway_engine.calculations import Executor, Source, result_hashes
    from railway_engine.widgets.versions import apply_patches

    versions = followup(service, h)
    spec = versions[0]["spec"]
    for result in versions:
        spec = apply_patches(spec, result["version"]["operations"])
        sources = {}
        for descriptor in spec["sources"]:
            saved = h.store.read_result(h.context, descriptor["handle"])
            sources[descriptor["id"]] = Source(
                table=saved["data"],
                columns=saved["columns"],
                row_lineage=saved["render_tables"]["row_lineage"],
                **saved["render_tables"]["source_metadata"],
            )
        execution = Executor(h.conn).execute(spec["steps"], sources)
        assert result_hashes(execution)["value_hash"] == result["version"]["data_hash"]
        meta = {
            "columns": execution["columns"],
            "coverage": execution["coverage"],
            "lineage": execution["row_lineage"],
        }
        expected = hashlib.sha256(
            json.dumps(
                meta, sort_keys=True, separators=(",", ":"), ensure_ascii=False
            ).encode()
        ).hexdigest()
        assert expected == result["version"]["metadata_hash"]


def test_missing_eu_base_after_index_preserves_successful_head(service, h):
    first = create(service, h)
    wid = first["spec"]["id"]
    indexed = approved_call(service, "step_rescale", rescale(wid), h.ctx(1))
    unavailable = h.source(
        [("EU", "2010", None), ("EU", "2015", "4"), ("EU", "2023", "8")]
    )
    before = h.counts()
    refused = approved_call(service,
        "step_append",
        {"widget_id": wid, "position": "auto", "show": True, "handle": unavailable},
        h.ctx(2),
    )
    assert refused["code"] == "BASE_MISSING"
    assert h.counts() == before
    assert service.read(h.context, wid) == indexed


def test_existing_gap_reason_and_raw_flags_survive_index(service, h):
    source = h.source(
        [("HU", "2010", "10"), ("HU", "2015", None), ("HU", "2023", "20")],
        estimated=True,
    )
    first = create(service, h, handle=source)
    indexed = approved_call(service, "step_rescale", rescale(first["spec"]["id"]), h.ctx(1))
    field = indexed["spec"]["view"]["slots"]["y"]
    gap = indexed["execution"]["table"][1]["cells"][field]
    assert gap["value"] is None and gap["missing_reason"] == "not_observed"
    assert gap["flags"] == ["e"]
