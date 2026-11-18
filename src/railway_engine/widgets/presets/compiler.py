"""Pure preset compilation and materialization over C's closed wire contracts.

Only this server module computes geometry, coverage guards and line segments.
Analytic summaries are supplied by V's shared calculation registry.
"""

import itertools
import json
import re
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal, localcontext
from hashlib import sha256
from uuid import UUID

from railway_engine.calculations import CalculationError
from railway_engine.calculations.contracts import validator

from .markers import MARKERS
from .summary import single_period_summary, summary_fields

CHANNELS = (
    "x",
    "x2",
    "y",
    "y2",
    "color",
    "fill",
    "size",
    "shape",
    "opacity",
    "stroke_dash",
    "text",
    "detail",
    "order",
    "key",
    "href",
)
TABLES = ("main", "gaps", "annotations", "endpoints", "nodes", "links", "bands")
RESERVED = "_vw_"


@dataclass(frozen=True)
class PresetDef:
    id: str
    label: str
    family: str
    coordinate: str
    mark: str
    min_size: tuple
    preferred_size: tuple
    emits: tuple

    @property
    def layout_hints(self):
        return {
            "min_cols": self.min_size[0],
            "min_rows": self.min_size[1],
            "pref_cols": self.preferred_size[0],
            "pref_rows": self.preferred_size[1],
            "aspect": None,
            "compact_preset": None,
            "compact_below_cols": None,
        }


REGISTRY = {
    p.id: p
    for p in (
        PresetDef(
            "key_number",
            "Key number",
            "lookup",
            "card",
            "kpi",
            (2, 2),
            (3, 2),
            ("point",),
        ),
        PresetDef(
            "line",
            "Line",
            "time_series",
            "cartesian",
            "line",
            (4, 3),
            (6, 4),
            ("point",),
        ),
        PresetDef(
            "bar", "Bar", "comparison", "cartesian", "bar", (4, 3), (6, 4), ("point",)
        ),
        PresetDef(
            "table", "Table", "table", "table", "cell", (4, 3), (6, 5), ("row", "cell")
        ),
        PresetDef(
            "source_comparison",
            "Source comparison",
            "sources",
            "table",
            "cell",
            (4, 3),
            (6, 4),
            ("cell", "row"),
        ),
    )
}


def _validate(name, value):
    errors = list(validator(name).iter_errors(value))
    if errors:
        raise CalculationError("INVALID_ARGUMENT", errors[0].message)


def _hash(value):
    return sha256(
        json.dumps(
            value,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        ).encode()
    ).hexdigest()


def _field(name, kind="nominal", mapping=None):
    return (
        None
        if name is None
        else {"field": name, "type": kind, "unit": None, "format": None, "map": mapping}
    )


def _layer(id_, mark, data="main", **channels):
    return {
        "id": id_,
        "mark": mark,
        "data": data,
        "encoding": {k: None for k in CHANNELS}
        | {"tooltip": ["_vw_label", "_vw_display", "_vw_unit", "_vw_description"]}
        | channels,
        "annotation_id": None,
    }


def _scale(kind, *, zero=None, domain=None, palette=None):
    return {
        "type": kind,
        "grain": None,
        "zero": zero,
        "domain": domain,
        "palette": palette,
    }


def _shape(execution, source):
    columns, _rows = execution["columns"], execution["table"]
    names = [c["name"] for c in columns]
    measure = source.value_field if source.value_field in names else None
    if (
        measure
        and next(c for c in columns if c["name"] == measure)["data_type"] != "decimal"
    ):
        measure = None
    period = source.period_field if source.period_field in names else None
    series = (
        source.series_key[0]
        if source.series_key and source.series_key[0] in names
        else None
    )
    return names, measure, period, series


def _default_slots(execution, source):
    names, measure, period, series = _shape(execution, source)
    return {
        "source_id": "source",
        "x": period or series,
        "y": measure,
        "series": series,
        "facet": None,
        "value": measure,
        "label": "subject" if "subject" in names else series,
        "columns": names,
        "compare_by": None,
        "y_scale": "linear",
        "label_points": "none",
        "decimals": 1,
        "status_styling": True,
        "x_domain": None,
        "visible_series": [],
    }


def _requirements(preset, execution, slots):
    rows = execution["table"]
    names = {c["name"]: c for c in execution["columns"]}
    measure = slots["value"] if preset == "key_number" else slots["y"]
    numeric = measure in names and names[measure]["data_type"] == "decimal"
    x = slots["x"]
    if preset == "key_number" and (len(rows) != 1 or not numeric):
        return "exactly one row and an explicit decimal measure"
    if preset in ("line", "bar") and (not numeric or x not in names):
        return "a decimal measure and a category or ordered period"
    if preset == "line":
        if names[x]["data_type"] not in ("period", "date"):
            return "an ordered time field"
        series_count = len({r["values"].get(slots["series"]) for r in rows})
        minimum_periods = 2 if series_count > 1 else 3
        if len({r["values"].get(x) for r in rows}) < minimum_periods:
            return f"at least {minimum_periods} distinct periods"
        if len({r["values"].get(slots["series"]) for r in rows}) > 20:
            return "at most twenty series"
        coordinates = [
            (r["values"].get(slots["series"]), r["values"].get(x)) for r in rows
        ]
        if len(coordinates) != len(set(coordinates)):
            return "one row per series and period"
        if names[x]["data_type"] == "period":
            groups = {}
            grains = set()
            for series, period in coordinates:
                match = re.fullmatch(
                    r"([0-9]{4})(?:-Q([1-4])|-(0[1-9]|1[0-2]))?", str(period)
                )
                if not match:
                    return "a complete period grid at one native frequency"
                year, quarter, month = match.groups()
                grains.add("Q" if quarter else "M" if month else "A")
                position = (
                    int(year) * (4 if quarter else 12 if month else 1)
                    + int(quarter or month or 1)
                    - 1
                )
                groups.setdefault(series, []).append(position)
            if len(grains) != 1 or any(
                max(g) - min(g) + 1 != len(g) for g in groups.values()
            ):
                return "a complete period grid with explicit reasons for missing cells"
    if preset == "bar" and len(rows) > 40:
        return "at most forty bars"
    if preset == "source_comparison":
        if slots["compare_by"] != "statement_role" or "statement_role" not in names:
            return "statement_role comparison (publisher comparison is deferred)"
        label = slots["label"]
        if label not in names:
            return "an explicit subject field"
        pairs = [
            (r["values"].get(label), r["values"].get("statement_role")) for r in rows
        ]
        if len(pairs) != len(set(pairs)):
            return "at most one statement per subject and role"
        if any(
            role
            not in (
                "promise",
                "outcome",
                "condition",
                "forecast",
                "observation",
                "context",
            )
            for _, role in pairs
        ):
            return "a registered statement role"
    return None


def choose_view(execution, source):
    slots = _default_slots(execution, source)
    if "statement_role" in slots["columns"] and not _requirements(
        "source_comparison", execution, slots | {"compare_by": "statement_role"}
    ):
        return "source_comparison"
    return "line" if not _requirements("line", execution, slots) else "table"


def _slots(preset, execution, source, overrides):
    slots = _default_slots(execution, source)
    if preset == "bar" and slots["series"] and len({
        row["values"].get(source.period_field) for row in execution["table"]
    }) <= 1:
        slots["x"] = slots["series"]
    if preset == "source_comparison":
        slots["compare_by"] = "statement_role"
    if overrides:
        if set(overrides) - set(slots):
            raise CalculationError(
                "INVALID_ARGUMENT", "Unknown slot or client-supplied IR."
            )
        slots.update(deepcopy(overrides))
    # Consume the canonical slot definition, not a second wire schema.
    schema = "schema/widget.schema.json#/properties/view/properties/slots"
    _validate(schema, slots)
    if (
        slots["facet"]
        or slots["compare_by"] == "publisher"
        or slots["visible_series"]
        or slots["x_domain"]
        or slots["y_scale"] != "linear"
    ):
        raise CalculationError(
            "UNSUPPORTED_FEATURE", "This display option is deferred."
        )
    names = {c["name"] for c in execution["columns"]}
    for key in ("x", "y", "series", "value", "label"):
        if slots[key] is not None and slots[key] not in names:
            raise CalculationError(
                "VIEW_INCOMPATIBLE",
                "Unknown column: " + slots[key],
                field=key,
                allowed_values=sorted(names),
            )
    if set(slots["columns"]) - names:
        raise CalculationError("VIEW_INCOMPATIBLE", "Unknown table column.")
    reason = _requirements(preset, execution, slots)
    if reason:
        raise CalculationError(
            "VIEW_INCOMPATIBLE",
            f"A {preset} needs {reason}; use table.",
            allowed_values=["table"],
        )
    return slots


def _cell_view(cell, column, row, metadata, citations):
    c = deepcopy(cell)
    if (
        metadata.get("strength")
        in ("ocr_read", "model_read", "generated", "text_layer_unchecked")
        and c["value"] is not None
    ):
        raise CalculationError(
            "VIEW_INCOMPATIBLE", "Unverified text must remain a quote cell."
        )
    coverage = deepcopy(metadata.get("coverage"))
    if c["value_status"] == "estimated_chart_read" and not metadata.get("uncertainty"):
        raise CalculationError(
            "INVALID_ARGUMENT", "A chart read requires supplied uncertainty."
        )
    if metadata.get("uncertainty") and (
        c["value"] is None or Decimal(metadata["uncertainty"]["abs"]) < 0
    ):
        raise CalculationError(
            "INVALID_ARGUMENT", "Uncertainty needs a value and a nonnegative band."
        )
    if "partial" in c["cell_flags"]:
        if coverage is None:
            raise CalculationError(
                "INVALID_ARGUMENT", "A partial value requires coverage."
            )
        _validate("schema/execution.schema.json#/$defs/Coverage", coverage)
        below = (
            Decimal(coverage["weight_fraction"]) * 3 < 2
            if coverage["method"] == "weight"
            and coverage["weight_fraction"] is not None
            else coverage["observed"] * 3 < coverage["expected"] * 2
        )
        if below:
            c.update(
                value=None,
                value_status=None,
                cell_flags=[],
                missing_reason="below_coverage_floor",
                missing_detail=f"Only {coverage['observed']} of {coverage['expected']} reported",
            )
    display = (
        c["value"]
        if c["value"] is not None
        else (c["missing_detail"] or MARKERS[c["missing_reason"]]["label"])
    )
    return {
        "value": c["value"],
        "display": display,
        "unit_label": column["unit_code"] or "",
        "status": c["value_status"],
        "cell_flags": c["cell_flags"],
        "missing_reason": c["missing_reason"],
        "missing_detail": c["missing_detail"],
        "flags": c["flags"],
        "uncertainty": metadata.get("uncertainty"),
        "value_origin": metadata.get("value_origin"),
        "coverage": coverage,
        "citations": [
            deepcopy(citations[e]) for e in row["evidence_ids"] if e in citations
        ],
        "derivation": metadata.get("derivation"),
    }


def _materialize(
    execution, slots, measure, widget_id, version, cell_metadata, citations
):
    tables = {name: [] for name in TABLES}
    cells = []
    columns = {c["name"]: c for c in execution["columns"]}
    for original in execution["table"]:
        row = deepcopy(original)
        values = row["values"]
        if any(k.startswith(RESERVED) for k in values) or any(
            k.startswith(RESERVED) for k in row["cells"]
        ):
            raise CalculationError(
                "INVALID_ARGUMENT", "Input fields use the reserved render namespace."
            )
        if any(
            c["data_type"] == "decimal" and field not in row["cells"]
            for field, c in columns.items()
        ):
            raise CalculationError(
                "INVALID_ARGUMENT",
                "Every decimal column needs a closed cell status or missing reason.",
            )
        values.update(
            _vw_widget_id=widget_id,
            _vw_version=version,
            _vw_row_id=row["row_id"],
            _vw_x=str(values.get(slots["x"], "")),
            _vw_series=str(values.get(slots["series"], "")),
            _vw_subject=str(values.get(slots["label"], "")),
        )
        for field, value in row["cells"].items():
            if field not in columns:
                raise CalculationError(
                    "INVALID_ARGUMENT", "Cell has no column metadata."
                )
            if field not in values or values[field] != value["value"]:
                raise CalculationError(
                    "INVALID_ARGUMENT", "Cell and row values disagree."
                )
            metadata = cell_metadata.get(row["row_id"], {}).get(field, {})
            view = _cell_view(value, columns[field], row, metadata, citations)
            _validate("schema/cell-view.schema.json", view)
            values["_vw_cell_" + field] = len(cells)
            cells.append(view)
            # A display floor removes the number from *all* render data.
            if view["value"] != value["value"]:
                value.update(
                    value=view["value"],
                    value_status=view["status"],
                    cell_flags=view["cell_flags"],
                    missing_reason=view["missing_reason"],
                    missing_detail=view["missing_detail"],
                )
                values[field] = view["value"]
            if field == measure:
                values.update(
                    _vw_y=view["value"],
                    _vw_display=view["display"],
                    _vw_unit=view["unit_label"],
                    _vw_status=view["status"],
                    _vw_missing=view["missing_reason"],
                    _vw_column=field,
                    _vw_partial="partial" in view["cell_flags"],
                    _vw_break="break" in view["cell_flags"],
                    _vw_derived="derived" in view["cell_flags"],
                )
                text = [MARKERS[view["status"] or view["missing_reason"]]["label"]]
                text += [MARKERS[f]["label"] for f in view["cell_flags"]]
                text += view["flags"]
                if view["coverage"]:
                    cov = view["coverage"]
                    values["_vw_coverage"] = (
                        f"{cov['observed']} of {cov['expected']} reported"
                    )
                    text.append(values["_vw_coverage"])
                    text += cov["missing_members"]
                if view["missing_detail"]:
                    text.append(view["missing_detail"])
                text += [c["publisher"] for c in view["citations"]]
                values["_vw_description"] = "; ".join(text)
                if view["uncertainty"]:
                    with localcontext() as context:
                        context.prec = 600
                        amount, band = (
                            Decimal(view["value"]),
                            Decimal(view["uncertainty"]["abs"]),
                        )
                        values["_vw_low"], values["_vw_high"] = (
                            format(amount - band, "f"),
                            format(amount + band, "f"),
                        )
        values["_vw_label"] = (
            " · ".join(filter(None, [values["_vw_series"], values["_vw_x"]]))
            or values["_vw_subject"]
        )
        tables["main"].append(row)
        if values.get("_vw_missing") not in (None, "outside_span", "not_applicable"):
            tables["gaps"].append(deepcopy(row))
    partial_series = {
        r["values"]["_vw_series"]
        for r in tables["main"]
        if r["values"].get("_vw_partial")
    }
    for row in tables["main"] + tables["gaps"]:
        values = row["values"]
        if values["_vw_series"] in partial_series:
            values["_vw_series"] += " · reporting members"
            values["_vw_label"] = values["_vw_series"] + " · " + values["_vw_x"]
    return tables, cells


def _callout(annotation, rows):
    if annotation["text"]:
        return annotation["text"]
    if annotation["kind"] != "status_callout":
        return ""
    group = annotation["status"]
    selected = []
    for row in rows:
        values = row["values"]
        term = values.get("_vw_status") or values.get("_vw_missing")
        matches = (
            term in ("estimated_publisher", "estimated_chart_read")
            if group == "estimated"
            else term not in (None, "not_applicable", "outside_span")
            and bool(values.get("_vw_missing"))
            if group == "missing"
            else bool(values.get("_vw_" + group))
            if group in ("partial", "break")
            else term == group
        )
        if matches and (
            not annotation["row_ids"] or row["row_id"] in annotation["row_ids"]
        ):
            selected.append(values["_vw_label"] + ": " + MARKERS[term]["label"])
    text = "; ".join(selected)
    return (
        text
        if len(text) <= 1800
        else text[:1700] + "… See values and sources for all affected rows."
    )


def _segments(tables):
    groups = {}
    for row in tables["main"]:
        groups.setdefault(row["values"]["_vw_series"], []).append(row)
    for rows in groups.values():
        rows.sort(key=lambda r: r["values"]["_vw_x"])
        for left, right in itertools.pairwise(rows):
            if (
                left["values"].get("_vw_y") is None
                or right["values"].get("_vw_y") is None
            ):
                continue
            segment = "s-" + _hash([left["row_id"], right["row_id"]])[:24]
            for pos, item in enumerate((left, right)):
                row = deepcopy(item)
                row["row_id"] = segment + "-" + str(pos)
                row["values"].update(
                    _vw_segment=segment,
                    _vw_order=pos,
                    _vw_segment_status=right["values"]["_vw_status"],
                )
                tables["bands"].append(row)


def _ir(preset, slots, tables, execution):
    entry = REGISTRY[preset]
    x = _field("_vw_x", "ordinal")
    y = _field("_vw_y", "quantitative")
    color = _field("_vw_series")
    key = _field("_vw_row_id")
    main = _layer(
        "main",
        entry.mark,
        x=x,
        y=y,
        color=color,
        key=key,
        text=_field(slots["value"]) if preset == "key_number" else None,
    )
    layers = [main]
    if preset in ("line", "bar"):
        layers = [
            _layer(
                "gaps", "rect", "gaps", x=x, key=key, fill={"value": "token:missing"}
            )
        ]
        if preset == "line":
            layers.append(
                _layer(
                    "segments",
                    "line",
                    "bands",
                    x=x,
                    y=y,
                    color=color,
                    detail=_field("_vw_segment"),
                    order=_field("_vw_order", "ordinal"),
                    stroke_dash=_field(
                        "_vw_segment_status",
                        mapping={
                            "observed": "solid",
                            "provisional": "solid",
                            "estimated_publisher": "dashed",
                            "estimated_chart_read": "dashed",
                            "filled": "dotted",
                        },
                    ),
                )
            )
            main["mark"] = "point"
        layers.append(main)
    if preset == "table":
        layers = [
            _layer(
                "column-" + str(i),
                "quote"
                if field in ("quote", "statement", "text", "passage")
                else "cell",
                text=_field(field),
                key=key,
            )
            for i, field in enumerate(slots["columns"])
        ]
    if preset == "source_comparison":
        main["encoding"].update(
            x=_field("statement_role"),
            y=_field(slots["label"]),
            text=_field(
                next(
                    (
                        f
                        for f in ("statement", "quote", "text", slots["value"])
                        if f in slots["columns"]
                    ),
                    None,
                )
            ),
        )
    measure = next(
        (
            c
            for c in execution["columns"]
            if c["name"] == (slots["y"] or slots["value"])
        ),
        {},
    )
    title = (
        measure.get("label")
        if measure.get("base_period")
        else measure.get("unit_code") or measure.get("label")
    )
    return {
        "ir_version": 1,
        "coordinate": entry.coordinate,
        "scales": {
            "x": _scale(
                "ordinal", domain=list(dict.fromkeys(r["values"]["_vw_x"] for r in tables["main"]))
                if preset == "bar" and slots["x"] == slots["series"]
                else sorted({r["values"]["_vw_x"] for r in tables["main"]})
            )
            if preset in ("line", "bar")
            else None,
            "y": _scale("linear", zero=preset == "bar")
            if preset in ("line", "bar")
            else None,
            "color": _scale(
                "nominal",
                domain=sorted({r["values"]["_vw_series"] for r in tables["main"]}),
                palette="categorical",
            ),
        },
        "axes": {"x": {"title": slots["x"]}, "y": {"title": title}},
        "layers": layers,
        "legends": [],
        "facet": None,
        "projection": None,
        "geometry_set": None,
    }


def compile_view(
    preset,
    execution,
    source,
    *,
    widget_id,
    version,
    slots=None,
    annotations=(),
    cell_metadata=None,
    citations=None,
    summary=None,
    measure_description=None,
    preserve_order=False,
):
    """Compile a trusted complete result. Callers never pass an IR from a client.

    cell_metadata is keyed by row ID then column; it supplies only established
    CellView metadata (coverage, uncertainty, origin, derivation, text strength).
    summary is V.Executor.summary output, never computed in the browser.
    """
    _validate("schema/execution.schema.json", execution)
    try:
        UUID(widget_id)
    except (ValueError, TypeError, AttributeError) as exc:
        raise CalculationError(
            "INVALID_ARGUMENT", "A render needs a widget UUID."
        ) from exc
    if type(version) is not int or version < 1:
        raise CalculationError(
            "INVALID_ARGUMENT", "A render needs a positive committed version."
        )
    if preset == "auto":
        preset = choose_view(execution, source)
    if preset not in REGISTRY:
        raise CalculationError(
            "PRESET_NOT_LISTED", "Choose a registered preset.", allowed_values=REGISTRY
        )
    slots = _slots(preset, execution, source, slots)
    # Native cross-sections have a deterministic read-side order. A registry
    # ranking already carries its chosen order; never re-rank it for display.
    if (not preserve_order and not source.ordered and preset in ("bar", "table") and source.value_field
            and "rank" not in {c["name"] for c in execution["columns"]}
            and len({row["values"].get(source.period_field) for row in execution["table"]}) <= 1):
        execution = deepcopy(execution)
        field = slots["y"] or slots["value"]
        if field:
            execution["table"].sort(key=lambda row: (
                row["values"].get(field) is None or "partial" in row["cells"].get(field, {}).get("cell_flags", []),
                Decimal(row["values"][field]).copy_negate() if row["values"].get(field) is not None else Decimal(0),
                str(row["values"].get(slots["series"], row["row_id"])),
            ))
    if len({r["row_id"] for r in execution["table"]}) != len(execution["table"]):
        raise CalculationError("INVALID_ARGUMENT", "Row IDs must be unique.")
    measure = slots["value"] if preset == "key_number" else slots["y"] or slots["value"]
    tables, cells = _materialize(
        execution,
        slots,
        measure,
        widget_id,
        version,
        cell_metadata or {},
        citations or {},
    )
    if preset == "line":
        _segments(tables)
    for annotation in annotations:
        _validate("schema/widget.schema.json#/$defs/Annotation", annotation)
        tables["annotations"].append(
            {
                "row_id": annotation["id"],
                "values": {
                    "_vw_kind": annotation["kind"],
                    "_vw_text": _callout(annotation, tables["main"]),
                    "_vw_axis": annotation["axis"],
                    "_vw_value": annotation["value"],
                    "_vw_widget_id": widget_id,
                    "_vw_version": version,
                },
                "cells": {},
                "evidence_ids": annotation["evidence_ids"],
            }
        )
    if summary is not None:
        # Keep the shared calculation output exact, as server-owned string fields.
        unit = next(c["unit_code"] or "" for c in execution["columns"] if c["name"] == measure)
        for i, item in enumerate(summary["series"]):
            tables["annotations"].append(
                {
                    "row_id": f"summary-{i}",
                    "values": summary_fields(item, summary, source, unit, measure_description=measure_description),
                    "cells": {},
                    "evidence_ids": sorted({e for row in execution['table']
                        if all(row['values'].get(key) == value for key, value in item['series'].items())
                        for e in row['evidence_ids']}),
                }
            )
    for index,caveat in enumerate(source.caveats):
        tables['annotations'].append(dict(row_id='caveat:'+str(index),values={
            '_vw_kind':'summary','_vw_text':caveat,'_vw_widget_id':widget_id,'_vw_version':version},
            cells={},evidence_ids=[]))
    ir = _ir(preset, slots, tables, execution)
    for annotation in annotations:
        if annotation["kind"] == "reference_line":
            layer = _layer(
                "annotation-" + annotation["id"],
                "rule",
                "annotations",
                **{annotation["axis"]: {"datum": annotation["value"]}},
            )
            layer["annotation_id"] = annotation["id"]
            ir["layers"].append(layer)
    view = {"preset": preset, "slots": slots, "ir": ir}
    render_hash = _hash({"view": view, "tables": tables, "cells": cells})
    for rows in tables.values():
        for row in rows:
            row["values"]["_vw_render_hash"] = render_hash
    _validate("schema/view.schema.json", ir)
    _validate("schema/view.schema.json#/$defs/RenderTables", tables)
    allowed = []
    for candidate in REGISTRY:
        proposed = _default_slots(execution, source)
        if candidate == "source_comparison":
            proposed["compare_by"] = "statement_role"
        if not _requirements(candidate, execution, proposed):
            allowed.append(candidate)
    return {
        "view": view,
        "render_tables": tables,
        "cells": cells,
        "render_hash": render_hash,
        "layout_hints": REGISTRY[preset].layout_hints,
        "allowed_presets": allowed,
    }


def validate_spec(spec, *, client=False):
    """Validate stored grammar and semantic identities; reject client-written IR."""
    if client and "ir" in spec.get("view", {}):
        raise CalculationError("INVALID_ARGUMENT", "The view IR is server-written.")
    _validate("schema/widget.schema.json", spec)
    items = [
        x
        for key in (
            "sources",
            "steps",
            "params",
            "controls",
            "annotations",
            "interactions",
        )
        for x in spec[key]
    ]
    if len({x["id"] for x in items}) != len(items):
        raise CalculationError("INVALID_ARGUMENT", "Item IDs collide.")
    by_id = {x["id"]: x for x in items} | {"view": spec["view"]}
    for param in spec["params"]:
        for bind in param["binds"]:
            target = by_id.get(bind["item_id"], {})
            if bind["field"] not in target or target[bind["field"]] != param["value"]:
                raise CalculationError(
                    "INVALID_ARGUMENT", "Parameter binding is absent or out of sync."
                )
    for control in spec["controls"]:
        if control["param_id"] not in {p["id"] for p in spec["params"]}:
            raise CalculationError("INVALID_ARGUMENT", "Control parameter is absent.")


def materialize_snapshot(
    spec, execution, source, *, executor=None, citations=None, cell_metadata=None, measure_description=None
):
    """Read-side composition port for a committed W snapshot; never writes a version."""
    validate_spec(spec)
    source = source.with_result(
        execution, value_field=spec["view"]["slots"]["y"] or source.value_field
    )
    periods = sorted(
        {r["values"].get(source.period_field) for r in source.table} - {None}
    )
    summary = (
        executor.summary(source, from_period=periods[0], to_period=periods[-1])
        if executor and len(periods) >= 2 and source.value_field
        else None
    )
    if len(periods) == 1 and source.value_field:
        summary = single_period_summary(source)
    return compile_view(
        spec["view"]["preset"],
        execution,
        source,
        widget_id=spec["id"],
        version=spec["version"],
        slots=spec["view"]["slots"],
        annotations=spec["annotations"],
        citations=citations,
        cell_metadata=cell_metadata,
        summary=summary,
        measure_description=measure_description,
    )
