"""Closed edit builders; the model never supplies primitives or spec fragments."""

from copy import deepcopy
from decimal import Decimal

from railway_engine.calculations import CalculationError

from .errors import EditError
from .projection import project
from .storage import execution_from_source


def execute(executor, spec, resolved):
    sources = {key: value.source for key, value in resolved.items()}
    if not spec["steps"] and not next(iter(sources.values())).value_field:
        return execution_from_source(next(iter(sources.values())))
    return executor.execute(spec["steps"], sources)


def _position(spec, position, append=False):
    if position == "end":
        return len(spec["steps"])
    if position == "auto":
        if append:
            return next(
                (i for i, s in enumerate(spec["steps"]) if s["op"] != "append"),
                len(spec["steps"]),
            )
        return len(spec["steps"])
    for index, step in enumerate(spec["steps"]):
        if step["id"] == position:
            return index + 1
    raise CalculationError(
        "ITEM_NOT_FOUND",
        "No step matches position.",
        field="position",
        allowed_values=["auto", "end"] + [s["id"] for s in spec["steps"]],
    )


def _prefix(executor, spec, resolved, position):
    if not position:
        return execution_from_source(resolved["source"].source)
    return execute(executor, dict(spec, steps=spec["steps"][:position]), resolved)


def add_step(executor, spec, args, tool, ident, resolved, actor):
    index = _position(spec, args["position"], append=tool == "step_append")
    if tool == "step_append":
        step = {
            "id": ident,
            "op": "append",
            "source_id": "source",
            "right_source": ident + "-source",
            "require_same": [
                "metric_id",
                "unit_id",
                "frequency",
                "definition_id",
                "price_basis",
            ],
            "enabled": True,
        }
        spec["steps"].insert(index, step)
        spec["sources"].append(resolved[ident + "-source"].descriptor)
        return "+ " + resolved[ident + "-source"].descriptor["label"] + " series"
    before = _prefix(executor, spec, resolved, index)
    field = args["field"] or spec["view"]["slots"]["y"]
    names = [c["name"] for c in before["columns"]]
    if field not in names:
        repair = None
        producers = [s for s in spec["steps"][index:] if s.get("as") == field]
        numeric = [c["name"] for c in before["columns"] if c["data_type"] == "decimal"]
        if len(producers) == 1:
            repair = {
                "tool": tool,
                "arguments": dict(args, position=producers[0]["id"]),
            }
        elif not producers and len(numeric) == 1:
            repair = {"tool": tool, "arguments": dict(args, field=numeric[0])}
        raise EditError(
            "COLUMN_NOT_AT_POSITION",
            f"Column '{field}' does not exist at this position.",
            field="field",
            allowed_values=names,
            repair=repair,
        )
    source = resolved["source"].source
    if args["base_item"] is not None:
        raise CalculationError(
            "UNSUPPORTED_FEATURE", "Only a period base is enabled.", field="base_item"
        )
    if args["base_period"] is None:
        raise CalculationError(
            "INVALID_ARGUMENT", "base_period is required.", field="base_period"
        )
    step = dict(
        id=ident,
        op="rescale",
        source_id="source",
        field=field,
        method="index_base",
        basis="period",
        base_period=args["base_period"],
        base_item=None,
        order_by=source.period_field,
        per=list(source.series_key) if args["per"] is None else args["per"],
        scale=args["scale"] or "100",
        enabled=True,
        **{"as": "index_" + ident},
    )
    spec["steps"].insert(index, step)
    if args["show"]:
        spec["view"]["slots"]["y"] = spec["view"]["slots"]["value"] = step["as"]
        spec["annotations"].append(
            {
                "id": ident + "-reference",
                "kind": "reference_line",
                "axis": "y",
                "value": step["scale"],
                "value_end": None,
                "text": "index base",
                "status": None,
                "row_ids": [],
                "evidence_ids": [],
                "created_by": "system",
            }
        )
        spec["params"].append(
            {
                "id": ident + "-base",
                "name": "base_period",
                "label": "Index base",
                "type": "period",
                "grain": {"A": "year", "Q": "quarter", "M": "month"}[source.frequency],
                "value": step["base_period"],
                "domain": None,
                "scope": "server",
                "mode": "on_demand",
                "binds": [{"item_id": ident, "field": "base_period"}],
                "created_by": "system",
            }
        )
        spec["controls"].append(
            {
                "id": ident + "-control",
                "param_id": ident + "-base",
                "kind": "select",
                "placement": "header",
                "label": "Index base",
            }
        )
    return f"+ index {step['base_period']} = {step['scale']}"


def annotate(spec, args, ident, execution, actor):
    from .display import annotation_text
    text = annotation_text(args)
    rows = [row for row in execution['table'] if args['row_id'] is None or row['row_id']==args['row_id']]
    cells = [cell for row in rows for cell in row['cells'].values()]
    groups = set()
    for cell in cells:
        status = cell["value_status"]
        if status in ("estimated_publisher", "estimated_chart_read", "filled"):
            groups.add("estimated")
        if status == "provisional":
            groups.add("provisional")
        groups.update(set(cell["cell_flags"]) & {"break", "partial"})
        if (
            cell["missing_reason"] is not None
            and cell["missing_reason"] != "not_applicable"
        ):
            groups.add("missing")
    if args["row_id"] is not None and args["row_id"] not in {
        r["row_id"] for r in execution["table"]
    }:
        raise CalculationError(
            "ITEM_NOT_FOUND", "Annotation row does not exist.", field="row_id"
        )
    if args["kind"] == "status_callout" and args["status"] not in groups:
        raise CalculationError(
            "UNKNOWN_STATUS_GROUP",
            "No matching status group in this widget.",
            field="status",
            allowed_values=sorted(groups),
        )
    if args["kind"] == "reference_line" and (
        args["axis"] is None or args["value"] is None
    ):
        raise CalculationError(
            "INVALID_ARGUMENT", "A reference line requires axis and value."
        )
    if args["kind"] == "note" and not args["text"]:
        raise CalculationError(
            "INVALID_ARGUMENT", "A note requires text.", field="text"
        )
    evidence = {eid for row in execution["table"] for eid in row["evidence_ids"]}
    if not set(args["evidence_ids"] or []) <= evidence:
        raise CalculationError(
            "INVALID_ARGUMENT",
            "Annotation evidence must belong to this result.",
            field="evidence_ids",
        )
    spec["annotations"].append(
        {
            "id": ident,
            "kind": args["kind"],
            "axis": args["axis"],
            "value": args["value"],
            "value_end": None,
            "text": text,
            "status": args["status"],
            "row_ids": [args["row_id"]] if args["row_id"] else [],
            "evidence_ids": sorted({eid for row in rows for eid in row["evidence_ids"]}),
            "created_by": actor,
        }
    )
    return (
        "+ call-out: " + args["status"]
        if args["kind"] == "status_callout"
        else "+ " + args["kind"].replace("_", " ")
    )


def control(spec, args):
    if args["kind"] == "view":
        if args["preset"] is None or args["base_period"] is not None:
            raise CalculationError(
                "INVALID_ARGUMENT", "View control requires only preset."
            )
        old = spec["view"]["preset"]
        spec["view"]["preset"] = args["preset"]
        return f"view: {old} → {args['preset']}"
    if args["base_period"] is None or args["preset"] is not None:
        raise CalculationError(
            "INVALID_ARGUMENT", "Base control requires only base_period."
        )
    shown = spec["view"]["slots"]["y"]
    step = next(
        (s for s in spec["steps"] if s["op"] == "rescale" and s["as"] == shown), None
    )
    if step is None:
        raise CalculationError(
            "ITEM_NOT_FOUND", "No displayed index has a base control."
        )
    old = step["base_period"]
    step["base_period"] = args["base_period"]
    for param in spec["params"]:
        if {"item_id": step["id"], "field": "base_period"} in param["binds"]:
            param["value"] = args["base_period"]
    return f"index base: {old} → {args['base_period']}"


def update_projection(spec, execution, resolved, previous=None):
    projected = project(
        spec["view"]["preset"],
        execution,
        resolved["source"].source,
        spec["view"]["slots"]["y"],
    )
    # A hidden calculation may add columns, but must not change a user's view.
    if (
        previous
        and previous["view"]["slots"]["y"] == spec["view"]["slots"]["y"]
        and previous["view"]["preset"] == spec["view"]["preset"]
    ):
        displayed = spec["view"]["slots"]["y"]
        old_column = next(
            (c for c in previous["execution_columns"] if c["name"] == displayed), None
        )
        new_column = next(
            (c for c in execution["columns"] if c["name"] == displayed), None
        )
        if old_column == new_column:
            spec["view"] = deepcopy(previous["view"])
            return
    spec["view"] = projected


def common_bases(executor, spec, resolved, ident):
    """Offer only exact periods with usable values in every requested series."""
    index = next(i for i, s in enumerate(spec["steps"]) if s["id"] == ident)
    step = spec["steps"][index]
    prefix = _prefix(executor, spec, resolved, index)
    by_series = {}
    for row in prefix["table"]:
        key = tuple(row["values"][f] for f in step["per"])
        choices = by_series.setdefault(key, set())
        cell = row["cells"][step["field"]]
        if (
            cell["value"] is not None
            and Decimal(cell["value"]) != 0
            and "partial" not in cell["cell_flags"]
        ):
            choices.add(row["values"][step["order_by"]])
    periods = sorted(set.intersection(*by_series.values())) if by_series else []
    valid = []
    for period in periods:
        candidate = deepcopy(spec)
        candidate['steps'][index]['base_period'] = period
        try:
            execute(executor, candidate, resolved)
        except CalculationError:
            continue
        valid.append(period)
    return valid[:1000]


def base_refusal(executor, spec, resolved, args, ident, error):
    """Offers are advisory: choosing one requires an explicit new operation."""
    periods = common_bases(executor, spec, resolved, ident)
    options = []
    if 'method' in args:
        options = [dict(label=period,call=dict(tool='step_rescale',arguments=dict(args,base_period=period))) for period in periods[:3]]
    ask = dict(question='Which available base period should be used?',options=options) if len(options)>=2 else None
    return EditError(error.code, str(error), field='base_period', allowed_values=periods,ask=ask)
