"""Synthetic rows published through T, persisted through S; no provider stand-ins."""

from copy import deepcopy
import os
from dataclasses import asdict
from hashlib import sha256
from uuid import uuid4

from psycopg import sql
from psycopg.types.json import Jsonb

from railway_engine.calculations import Source
from railway_engine.db.serving import ServingStore


def insert(conn, table, **values):
    return str(
        conn.execute(
            sql.SQL("INSERT INTO {} ({}) VALUES ({}) RETURNING id").format(
                sql.Identifier(*table.split(".")),
                sql.SQL(",").join(map(sql.Identifier, values)),
                sql.SQL(",").join(sql.Placeholder() for _ in values),
            ),
            tuple(values.values()),
        ).fetchone()[0]
    )


def col(name, dtype="string", **kw):
    c = {
        "name": name,
        "data_type": dtype,
        "label": name,
        "measure_kind": None,
        "unit_code": None,
        "unit_dimension": None,
        "scale_to_base": None,
        "additive_axes": [],
        "time_rollup": "none",
        "geo_rollup": "none",
        "price_basis": None,
        "currency": None,
        "adjustment": None,
        "flag_column": None,
        "coverage_column": None,
        "base_period": None,
        "value_origin_column": None,
    }
    return c | kw


class Harness:
    def __init__(self, conn):
        self.conn, self.store = conn, ServingStore(conn)
        self.context = {
            "workspace_id": insert(
                conn,
                "app.workspace",
                slug="w-" + uuid4().hex,
                name="W synthetic",
                kind="test",
            ),
            "user_id": insert(
                conn,
                "app.user_account",
                display_name="W synthetic",
                platform_role="editor",
            ),
            "conversation_id": None,
            "agent_run_id": None,
            "task_id": None,
            "turn_id": None,
            "tool_call_id": None,
            "idempotency_key": str(uuid4()),
            "origin": "control",
            "base_version": None,
            "task": None,
            "source_asof": "2026-11-15T00:00:00Z",
            "system_asof": "2099-01-01T00:00:00Z",
        }
        self.context["conversation_id"] = str(
            self.store.create_conversation(self.context, "W synthetic")
        )
        self.turn = str(uuid4())
        self.run = self.new_run(self.turn)
        self.seq = 0
        self.left = self.source(
            [("A", "2010", "20"), ("A", "2015", "25"), ("A", "2023", "30")]
        )
        self.right = self.source(
            [("B", "2010", "40"), ("B", "2015", "60"), ("B", "2023", "80")],
            estimated=True,
        )

    def new_run(self, task):
        msg = self.store.append_user_message(
            self.context,
            {"role": "user", "parts": [], "client_request_id": uuid4().hex},
        )
        run = self.store.start_run(
            self.context | {"task_id": task},
            {
                "trigger_message_id": msg["id"],
                "client_request_id": uuid4().hex,
                "model_profile": "synthetic",
                "prompt_profile": "edit",
                "budget_profile": "standard",
                "prompt_manifest_version": "1",
                "runtime_version": "test",
            },
        )
        return run["id"]

    def ctx(self, base, *, control=False, origin=None, resume=False):
        ctx = self.context | {
            "base_version": base,
            "idempotency_key": str(uuid4()),
            "origin": origin or ("control" if control else "chat"),
        }
        if not control:
            if resume:
                self.run = self.new_run(self.turn)
                self.seq = 0
            self.seq += 1
            ctx.update(agent_run_id=self.run, task_id=self.turn, turn_id=self.turn)
            call = self.store.record_tool_call(
                ctx,
                {
                    "seq": self.seq,
                    "attempt_no": 1,
                    "mcp_server": "rail-workspace",
                    "tool_name": "synthetic",
                    "contract_version": "1",
                    "args": {},
                    "allowed": True,
                    "status": "ok",
                },
            )
            ctx["tool_call_id"] = call["id"]
        return ctx

    def source(self, points, *, estimated=False, definition="synthetic-v1", frequency="A"):
        conn = self.conn
        source = insert(
            conn,
            "raw.source",
            source_key=uuid4().hex,
            publisher_label="Synthetic W",
            kind="statistical",
        )
        from io import BytesIO
        from pathlib import Path
        from railway_engine.storage import Storage
        from railway_engine.storage.manifests import canonical_bytes
        from railway_engine.documents.publication.lineage import (
            register_capture_inputs,
            config_digest,
        )

        assert (Path.home() / "railway-data/README.md").is_file()
        raw = (
            Path(os.environ.get('RAIL_TEST_RAW_ROOT', Path.home() / "railway-data/b-evpub/W")) / conn.info.dbname / "raw"
        )
        raw.mkdir(parents=True, exist_ok=True)
        storage = Storage(raw, conn)
        payload = dict(
            source_id=source,
            points=[dict(geo=g, period=p, value=v) for g, p, v in points],
            estimated=estimated,
            definition=definition,
        )
        digest = storage.put(
            BytesIO(canonical_bytes(payload)),
            dict(
                source_id=source,
                run_id=None,
                artifact_class="publisher_response",
                durability="original",
                retention_class="original",
                media_type="application/json",
            ),
        )["sha256"]
        fetch = insert(
            conn,
            "raw.fetch",
            source_id=source,
            request_key="fixture",
            requested_uri="https://example.org/synthetic",
            request=Jsonb({}),
            trigger="manual",
            capture_kind="http",
            outcome="new_bytes",
            artifact_sha=digest,
            captured_at="2026-01-01",
        )
        dataset = self.store._call(
            "core.create_dataset",
            {
                "source_id": source,
                "publisher_code": "synthetic",
                "release_lineage": "1",
                "title": "Synthetic W",
                "domain": "stats",
            },
        )
        edition = self.store._call(
            "core.register_edition",
            {
                "dataset_id": str(dataset),
                "edition_key": digest,
                "first_fetch_id": fetch,
                "captured_basis": "captured",
                "scope": {},
                "completeness": "partial",
            },
        )
        processor = "test.w_" + uuid4().hex + "@1"
        conn.execute(
            """INSERT INTO ops.processor(processor_key,owner_role,lane,queue_key,priority_class,max_attempts,backoff,timeout_s,heartbeat_s,idempotency_template,payload_schema,result_schema,cost_class,concurrency_cap,network,event_fields,handler,test_ref)
             VALUES (%s,'acq_writer','cpu','test','admin',1,'{}',60,10,'test:{id}','{}','{}','none',1,'none','{}','test:handler','tests/engine/W')""",
            (processor,),
        )
        observations, evidence, series = [], [], {}
        for i, (geo, period, value) in enumerate(points):
            if geo not in series:
                series[geo] = str(
                    self.store._call(
                        "stats.create_series",
                        {
                            "dataset_id": str(dataset),
                            "series_key": geo,
                            "dimensions": {"geo": geo, "freq": frequency},
                            "unit_code": "UNIT",
                        },
                    )
                )
            eid = insert(
                conn,
                "raw.evidence",
                artifact_sha=digest,
                selector_type="json_pointer",
                selector=Jsonb({"pointer": f"/points/{i}/value"}),
                selector_digest=sha256((geo + period).encode()).hexdigest(),
                retention="original_bytes",
                display="full",
                strength="native_verified",
            )
            evidence.append(eid)
            observations.append(
                {
                    "series_id": series[geo],
                    "period_key": period,
                    "evidence_id": eid,
                    "value_num": value,
                    "value_raw": value or ":",
                    "value_status": ("estimated_publisher" if estimated else "observed")
                    if value
                    else None,
                    "missing_reason": None if value else "not_observed",
                    "flags": ["e"] if estimated else [],
                }
            )
        pin = register_capture_inputs(
            conn,
            storage,
            source_id=source,
            sha=digest,
            processor_key=processor,
            processor_version="1",
            settings=dict(estimated=estimated, definition=definition),
            code_path=__file__,
        )
        reading = self.store._call(
            "core.start_reading",
            edition,
            processor,
            "1",
            config_digest("a" * 64, pin),
            "primary",
        )
        self.store._call(
            "core.publish_reading",
            reading,
            {"input_manifest_sha": pin, "observations": observations, "records": []},
        )
        rows, lineage, citations = [], {}, []
        for (geo, period, value), eid in zip(points, evidence):
            record = str(
                conn.execute(
                    "SELECT id FROM core.record WHERE evidence_id=%s", (eid,)
                ).fetchone()[0]
            )
            cell = {
                "value": value,
                "value_status": ("estimated_publisher" if estimated else "observed")
                if value
                else None,
                "cell_flags": [],
                "missing_reason": None if value else "not_observed",
                "missing_detail": None,
                "flags": ["e"] if estimated else [],
            }
            rows.append(
                {
                    "row_id": record,
                    "values": {"geo": geo, "period": period, "value": value},
                    "cells": {"value": cell},
                    "evidence_ids": [eid],
                }
            )
            lineage[record] = [
                {
                    "record_id": record,
                    "role": "value",
                    "step_id": None,
                    "decision_id": None,
                }
            ]
            citations.append(
                {
                    "evidence_id": eid,
                    "kind": "table_cell",
                    "publisher": "Synthetic W",
                    "title": "Synthetic test",
                    "edition": str(edition),
                    "known_from": "2026-01-01T00:00:00Z",
                    "locator_summary": f"{geo} {period}",
                    "open_route": "/api/evidence/" + eid,
                }
            )
        columns = [
            col("geo"),
            col("period", "period"),
            col(
                "value",
                "decimal",
                measure_kind="flow",
                unit_code="UNIT",
                unit_dimension="quantity",
                scale_to_base="1",
                adjustment="raw",
            ),
        ]
        src = Source(
            rows,
            columns,
            lineage,
            ("geo",),
            ("geo", "period"),
            "period",
            "value",
            "synthetic",
            definition,
            frequency,
        )
        metadata = {
            k: v
            for k, v in asdict(src).items()
            if k not in ("table", "columns", "row_lineage")
        }
        payload = {
            "kind": "stats_query",
            "normalised_args": {},
            "source_time_basis": "captured",
            "engine_version": "synthetic/1",
            "columns": columns,
            "status": "success",
            "output": rows,
            "row_count": len(rows),
            "coverage": {},
            "warnings": [],
            "catalog_refs": [],
            "render_tables": {
                "source_metadata": metadata,
                "row_lineage": lineage,
                "citations": citations,
            },
        }
        return self.store.save_result(
            self.context | {"idempotency_key": str(uuid4())}, payload, []
        )["handle"]

    def counts(self):
        return tuple(
            self.conn.execute("SELECT count(*) FROM " + table).fetchone()[0]
            for table in (
                "serve.widget",
                "serve.widget_version",
                "serve.derived_result",
                "serve.result_input",
            )
        )


def rescale(wid, **kw):
    return {
        "widget_id": wid,
        "position": "auto",
        "show": True,
        "field": None,
        "method": "index_base",
        "base_period": "2010",
        "base_item": None,
        "per": None,
        "scale": None,
    } | kw


def annotation(wid, **kw):
    return {
        "widget_id": wid,
        "kind": "note",
        "text": "Synthetic note",
        "axis": None,
        "value": None,
        "value_end": None,
        "row_id": None,
        "status": None,
        "evidence_ids": None,
    } | kw


def content(spec):
    return {
        k: deepcopy(v)
        for k, v in spec.items()
        if k not in ("version", "parent_version", "provenance")
    }


def create(service, h, preset="table", handle=None):
    return service.call(
        "render_widget",
        {"handle": handle or h.left, "preset": preset, "title": "Synthetic widget"},
        h.ctx(None, control=True, origin="template"),
    )


def followup(service, h):
    from tests.engine.PA.helpers import approved_call
    first = create(service, h)
    wid = first["spec"]["id"]
    second = approved_call(service, "step_rescale", rescale(wid), h.ctx(1))
    third = approved_call(service,
        "step_append",
        {"widget_id": wid, "position": "auto", "show": True, "handle": h.right},
        h.ctx(2, resume=True),
    )
    fourth = approved_call(service,
        "widget_annotate",
        annotation(wid, kind="status_callout", status="estimated"),
        h.ctx(3),
    )
    assert all(r["ok"] for r in (first, second, third, fourth)), (
        first,
        second,
        third,
        fourth,
    )
    return first, second, third, fourth
