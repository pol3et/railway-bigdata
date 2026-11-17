"""Bounded direct field projection; full preset compilers/renderers belong to VW."""

from railway_engine.calculations import CalculationError

PRESETS = ("key_number", "line", "bar", "table", "source_comparison")


def project(preset, execution, source, value_field=None):
    columns, rows = execution["columns"], execution["table"]
    names = [c["name"] for c in columns]
    numeric = [c["name"] for c in columns if c["data_type"] == "decimal"]
    measure = value_field or (
        source.value_field if source.value_field in numeric else None
    )
    period = source.period_field if source.period_field in names else None
    series = source.series_key[0] if source.series_key else None
    category = series if preset == "bar" and series and len({
        row["values"].get(period) for row in rows
    }) <= 1 else period or series
    if preset == "auto":
        preset = (
            "source_comparison"
            if "statement_role" in names
            else "line"
            if period and measure
            else "table"
        )
    if preset not in PRESETS:
        raise CalculationError(
            "PRESET_NOT_LISTED", "Choose a supported preset.", allowed_values=PRESETS
        )
    requirement = None
    if preset == "key_number" and (len(rows) != 1 or measure is None):
        requirement = "exactly one row and an explicit decimal measure"
    if preset in ("line", "bar") and (not measure or not (period or series)):
        requirement = "a decimal measure and an ordered or categorical field"
    if (
        preset == "source_comparison"
        and "statement_role" not in names
        and "publisher" not in names
    ):
        requirement = "a statement_role or publisher column"
    if requirement:
        raise CalculationError(
            "VIEW_INCOMPATIBLE",
            f"A {preset} needs {requirement}; use table.",
            allowed_values=["table"],
        )
    column = next((c for c in columns if c["name"] == measure), None)
    label = None if column is None else column["label"]
    if column and column["base_period"]:
        label = column["label"]
    elif column and column["unit_code"]:
        label = column["unit_code"]
    slots = {
        "source_id": "source",
        "x": category,
        "y": measure,
        "series": series,
        "facet": None,
        "value": measure,
        "label": series,
        "columns": names,
        "compare_by": ("statement_role" if "statement_role" in names else "publisher")
        if preset == "source_comparison"
        else None,
        "y_scale": "linear",
        "label_points": "none",
        "decimals": 1,
        "status_styling": True,
        "x_domain": None,
        "visible_series": [],
    }
    encoding = {
        k: None
        for k in (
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
    }
    encoding["tooltip"] = names[:40]

    def field(name, kind="nominal", unit=None):
        return (
            None
            if name is None
            else {
                "field": name,
                "type": kind,
                "unit": unit,
                "format": None,
                "map": None,
            }
        )

    encoding.update(
        x=field(category, "temporal" if category == period else "nominal"),
        y=field(measure, "quantitative", label),
        color=field(series),
        text=field(measure, "quantitative", label) if preset == "key_number" else None,
    )
    ir = {
        "ir_version": 1,
        "coordinate": "card"
        if preset == "key_number"
        else "table"
        if preset in ("table", "source_comparison")
        else "cartesian",
        "scales": {"x": None, "y": None, "color": None},
        "axes": {"x": {"title": category}, "y": {"title": label}},
        "layers": [
            {
                "id": "main",
                "mark": {
                    "key_number": "kpi",
                    "line": "line",
                    "bar": "bar",
                    "table": "cell",
                    "source_comparison": "cell",
                }[preset],
                "data": "main",
                "encoding": encoding,
                "annotation_id": None,
            }
        ],
        "legends": [],
        "facet": None,
        "projection": None,
        "geometry_set": None,
    }
    return {"preset": preset, "slots": slots, "ir": ir}
