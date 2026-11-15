"""Synthetic test inputs expressed in C's frozen rows/columns/cells."""

from uuid import NAMESPACE_URL, uuid5


def uid(text):
    return str(uuid5(NAMESPACE_URL, "lane-v-synthetic:" + text))


def column(name, data_type="string", **overrides):
    result = {
        "name": name,
        "data_type": data_type,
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
    result.update(overrides)
    return result


def cell(value, status="observed", reason="not_observed", flags=(), raw=()):
    return {
        "value": value,
        "value_status": status if value is not None else None,
        "cell_flags": list(flags) if value is not None else [],
        "missing_reason": None if value is not None else reason,
        "missing_detail": None,
        "flags": list(raw),
    }


def source(points=None, source_id="s", **metadata):
    from railway_engine.calculations import Source

    points = (
        points if points is not None else [("A", "2010", "20"), ("A", "2023", "30")]
    )
    rows, lineage = [], {}
    for i, point in enumerate(points):
        geo, period, value, *_extras = point
        rid = f"{source_id}-{i}"
        data = value if isinstance(value, dict) else cell(value)
        rows.append(
            {
                "row_id": rid,
                "values": {
                    "geo": geo,
                    "period": period,
                    "value": data["value"],
                    "source_id": source_id,
                },
                "cells": {"value": data},
                "evidence_ids": [uid("evidence-" + rid)],
            }
        )
        lineage[rid] = [
            {
                "record_id": uid(rid),
                "role": "value",
                "step_id": None,
                "decision_id": None,
            }
        ]
    columns = [
        column("geo"),
        column("period", "period"),
        column("source_id"),
        column(
            "value",
            "decimal",
            measure_kind="flow",
            unit_code="units",
            unit_dimension="quantity",
            scale_to_base="1",
            adjustment="raw",
        ),
    ]
    defaults = {
        "series_key": ("geo",),
        "row_key": ("geo", "period"),
        "period_field": "period",
        "value_field": "value",
        "metric_id": "quantity",
        "definition_id": "quantity-v1",
        "frequency": "A",
    }
    defaults.update(metadata)
    return Source(table=rows, columns=columns, row_lineage=lineage, **defaults)


def index(step_id="i", source_id="s", **updates):
    result = dict(
        id=step_id,
        op="rescale",
        source_id=source_id,
        field="value",
        method="index_base",
        basis="period",
        base_period="2010",
        base_item=None,
        order_by="period",
        per=["geo"],
        scale="100",
        **{"as": "indexed"},
        enabled=True,
    )
    result.update(updates)
    return result


def append(**updates):
    result = {
        "id": "a",
        "op": "append",
        "source_id": "s",
        "right_source": "r",
        "require_same": [
            "metric_id",
            "unit_id",
            "frequency",
            "definition_id",
            "price_basis",
        ],
        "enabled": True,
    }
    result.update(updates)
    return result


def analyze_args(recipe="percent_change", **updates):
    result = {
        "handle": "h_synthetic",
        "recipe": recipe,
        "left_row_id": None,
        "right_row_id": None,
        "from_period": "2010",
        "to_period": "2023",
        "base_period": None,
        "per": [],
    }
    result.update(updates)
    return result


def values(result, name="indexed"):
    return [r["cells"][name]["value"] for r in result["table"]]
