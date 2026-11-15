"""Small synthetic render fixtures; never course data or held-out gold."""

import json
from copy import deepcopy
from pathlib import Path

from railway_engine.calculations import Source

ROOT = Path(__file__).resolve().parents[3]
WIDGET_ID = "00000000-0000-4000-8000-000000000031"


def column(name, dtype="string", **extra):
    return {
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
    } | extra


def cell(value="100", status="observed", reason=None, flags=()):
    return {
        "value": value,
        "value_status": status if value is not None else None,
        "missing_reason": reason,
        "missing_detail": None,
        "cell_flags": list(flags),
        "flags": [],
    }


def source(rows=None):
    if rows is None:
        rows = [
            {
                "row_id": f"r{i}",
                "values": {"geo": "Austria", "period": str(2010 + i), "value": v},
                "cells": {"value": cell(v)},
                "evidence_ids": [],
            }
            for i, v in enumerate(["100", "125", "110"])
        ]
    return Source(
        deepcopy(rows),
        [
            column("geo"),
            column("period", "period"),
            column(
                "value",
                "decimal",
                unit_code="million passenger-km",
                measure_kind="flow",
                unit_dimension="passenger_distance",
                scale_to_base="1",
                adjustment="raw",
            ),
        ],
        {r["row_id"]: [] for r in rows},
        ("geo",),
        ("geo", "period"),
        "period",
        "value",
        "synthetic",
        "synthetic",
        "A",
    )


def execution(src):
    return {
        "table": deepcopy(src.table),
        "columns": deepcopy(src.columns),
        "row_lineage": src.row_lineage,
        "diagnostics": [],
        "coverage": [],
        "executor_version": "synthetic/1",
        "durations_ms": {},
    }


def statistics():
    data = json.loads(
        (ROOT / "tests/fixtures/contracts/examples/statistics.json").read_text()
    )
    case = data["cases"][0]
    records = case["expected"]["rows"]
    return source(
        [
            {
                "row_id": f"annual-{i}",
                "values": {"geo": r["geo"], "period": r["period"], "value": r["value"]},
                "cells": {
                    "value": {k: v for k, v in r.items() if k not in ("geo", "period")}
                },
                "evidence_ids": [],
            }
            for i, r in enumerate(records)
        ]
    )


def comparison():
    src = source(
        [
            {
                "row_id": f"role-{i}",
                "values": {
                    "subject": "Opening",
                    "statement_role": role,
                    "statement": text,
                    "publisher": "Synthetic public report",
                    "date": "2026-01-01",
                },
                "cells": {},
                "evidence_ids": [],
            }
            for i, (role, text) in enumerate(
                [
                    ("promise", "Open by the stated deadline."),
                    ("outcome", "The source records the opening."),
                    ("condition", "Subject to completion of safety checks."),
                ]
            )
        ]
    )
    src.columns = [column(n) for n in src.table[0]["values"]]
    src.series_key, src.row_key = (), ("subject", "statement_role")
    src.period_field = src.value_field = ""
    return src
