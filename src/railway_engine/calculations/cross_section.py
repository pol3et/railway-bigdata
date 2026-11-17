"""Exact cross-section selection and ordering, with cell-specific provenance."""

from copy import deepcopy

from .core import (
    _PERIOD,
    _check_source,
    _column,
    _decimal,
    _derived_cell,
    _diagnostic,
    _digest,
    _display_groups,
    _groups,
    _json,
    _lineage,
    _role,
)
from .errors import CalculationError


def _validate_params(op, params):
    allowed = {
        "select_point": {"id", "period"},
        "rank": {"id", "order", "field", "as"},
        "top_n": {"id", "n", "order", "field"},
    }[op]
    if not isinstance(params, dict) or set(params) - allowed:
        raise CalculationError("INVALID_ARGUMENT", "Unknown operation parameters.")
    if not isinstance(params.get("id"), str) or not 1 <= len(params["id"]) <= 120:
        raise CalculationError("INVALID_ARGUMENT", "A bounded step ID is required.")
    if params.get("order", "desc") not in ("asc", "desc"):
        raise CalculationError("INVALID_ARGUMENT", "Order must be asc or desc.", field="order")
    if op == "top_n" and (type(params.get("n")) is not int or not 1 <= params["n"] <= 50000):
        raise CalculationError("INVALID_ARGUMENT", "n must be an integer from 1 to 50,000.", field="n")
    for field in ("field", "as"):
        if field in params and (not isinstance(params[field], str) or not 1 <= len(params[field]) <= 120):
            raise CalculationError("INVALID_ARGUMENT", "Column names must be bounded strings.", field=field)


def _series(source, row):
    return _json({field: row["values"][field] for field in source.series_key})


def _subset(source, rows):
    result = deepcopy(source)
    result.table = deepcopy(rows)
    ids = [row["row_id"] for row in rows]
    result.row_lineage = {rid: deepcopy(source.row_lineage[rid]) for rid in ids}
    result.cell_lineage = {rid: deepcopy(source.cell_lineage[rid]) for rid in ids}
    return result


def _select(source, params):
    period = params.get("period")
    if not isinstance(period, str) or not _PERIOD[source.frequency].fullmatch(period):
        raise CalculationError("INVALID_ARGUMENT", "Select a period of the source's native frequency.", field="period")
    result = _subset(source, [])
    missing = []
    for key, rows in sorted(_groups(source, source.series_key).items()):
        selected = next((row for row in rows if row["values"][source.period_field] == period), None)
        if selected is None:
            # Keep only stable dimensional context; no old observation is relabelled.
            selected = deepcopy(min(rows, key=lambda row: row["values"][source.period_field]))
            selected["row_id"] = "missing:" + _digest([source.metric_id, source.definition_id, key, period])
            selected["values"][source.period_field] = period
            selected["evidence_ids"] = []
            for field in selected["cells"]:
                selected["values"][field] = None
                selected["cells"][field] = {
                    "value": None, "value_status": None, "cell_flags": [],
                    "missing_reason": "not_observed", "missing_detail": None, "flags": [],
                }
            rid = selected["row_id"]
            result.row_lineage[rid] = []
            result.cell_lineage[rid] = {field: [] for field in selected["cells"]}
        else:
            rid = selected["row_id"]
            result.row_lineage[rid] = deepcopy(source.row_lineage[rid])
            result.cell_lineage[rid] = deepcopy(source.cell_lineage[rid])
        result.table.append(deepcopy(selected))
        if selected["cells"][source.value_field]["value"] is None:
            missing.append(rid)
    diagnostics = [_diagnostic("ENDPOINT_MISSING", "The exact requested period has no value; no nearest value was substituted.", params["id"], missing)] if missing else []
    return result, diagnostics


def _ordered(source, field, order):
    if len(source.table) > 40:
        raise CalculationError("ROW_LIMIT_EXCEEDED", "Cross-section comparisons support at most 40 series.")
    if _column(source, field)["data_type"] != "decimal":
        raise CalculationError("DECIMAL_COERCION", "Ordering requires a decimal measure.", field=field)
    groups = _groups(source, source.series_key)
    if any(len(rows) != 1 for rows in groups.values()) or len({row["values"][source.period_field] for row in source.table}) > 1:
        raise CalculationError("INVALID_ARGUMENT", "Ordering requires one comparable period per series.")
    if any("partial" in row["cells"][field]["cell_flags"] for row in source.table):
        raise CalculationError("PARTIAL_ENDPOINT", "Partial groups cannot enter a cross-section comparison.")
    present, missing = [], []
    for row in sorted(source.table, key=lambda row: _series(source, row)):
        (present if row["cells"][field]["value"] is not None else missing).append(row)
    # Decimal comparison is exact; unary negation would round at Decimal's context.
    present.sort(key=lambda row: _decimal(row["cells"][field]["value"]), reverse=order == "desc")
    return present, missing


def _rank(source, params):
    field, out = params.get("field", source.value_field), params.get("as", "rank")
    if out in {column["name"] for column in source.columns}:
        raise CalculationError("INVALID_ARGUMENT", "Output column already exists.", field="as")
    present, missing = _ordered(source, field, params.get("order", "desc"))
    result = _subset(source, present + missing)
    column = deepcopy(_column(source, field))
    column.update(name=out, label=out, measure_kind="index", unit_code="rank", unit_dimension="dimensionless",
                  scale_to_base="1", additive_axes=[], time_rollup="none", geo_rollup="none", price_basis=None,
                  currency=None, adjustment=None, base_period=None, flag_column=None, coverage_column=None,
                  value_origin_column=None)
    result.columns.append(column)
    population_cells = [row["cells"][field] for row in present]
    population_edges = _lineage([edge for row in present for edge in source.cell_lineage[row["row_id"]][field]])
    rank_edges = _lineage(population_edges + _role(population_edges, "selection_context", params["id"]))
    evidence = {item for row in present for item in row["evidence_ids"]}
    if len(evidence) > 256 or len(rank_edges) > 50000:
        raise CalculationError("ROW_LIMIT_EXCEEDED", "The ranking population exceeds provenance bounds.")
    previous, rank = None, 0
    for position, row in enumerate(result.table, start=1):
        rid = row["row_id"]
        cell = row["cells"][field]
        if cell["value"] is None:
            derived = deepcopy(cell)
            result.cell_lineage[rid][out] = deepcopy(result.cell_lineage[rid][field])
        else:
            value = _decimal(cell["value"])
            if value != previous:
                rank = position
            previous = value
            derived = _derived_cell(str(rank), population_cells)
            result.cell_lineage[rid][out] = deepcopy(rank_edges)
            result.row_lineage[rid] = _lineage(result.row_lineage[rid] + rank_edges)
            row["evidence_ids"] = sorted(set(row["evidence_ids"]) | evidence)
        row["values"][out] = derived["value"]
        row["cells"][out] = derived
    diagnostics = []
    if len({cell["value_status"] for cell in population_cells}) > 1:
        diagnostics.append(_diagnostic("MIXED_STATUSES", "Rank depends on the whole compared population; weakest status wins.", params["id"], [row["row_id"] for row in present]))
    if missing:
        diagnostics.append(_diagnostic("ENDPOINT_MISSING", "Missing values remain unranked.", params["id"], [row["row_id"] for row in missing]))
    return result, diagnostics


def run(op, source, params):
    _validate_params(op, params)
    _check_source(source)
    source = deepcopy(source)
    if source.cell_lineage is None:
        source.cell_lineage = {
            row["row_id"]: {field: deepcopy(source.row_lineage[row["row_id"]]) for field in row["cells"]}
            for row in source.table
        }
    if op == "select_point":
        result, diagnostics = _select(source, params)
        result, group_diagnostics = _display_groups(result)
    else:
        source, group_diagnostics = _display_groups(source)
        if op == "rank":
            result, diagnostics = _rank(source, params)
        else:
            field = params.get("field", source.value_field)
            present, missing = _ordered(source, field, params.get("order", "desc"))
            result = _subset(source, present[:params["n"]])
            diagnostics = [_diagnostic("ENDPOINT_MISSING", "Missing values are excluded from top_n.", params["id"], [row["row_id"] for row in missing])] if missing else []
    _check_source(result)
    return result, diagnostics + group_diagnostics
