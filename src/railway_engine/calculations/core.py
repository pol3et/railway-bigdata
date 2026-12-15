"""Engine-neutral guards, propagation, row lineage and bounded execution."""

import json
import re
from copy import deepcopy
from dataclasses import dataclass, replace
from decimal import Decimal
from hashlib import sha256
from time import monotonic_ns

from jsonschema import ValidationError

from .contracts import validator
from .errors import CalculationError
from .group_scope import GroupProof, classify_group
from .templates import PostgresTemplates

VERSION = "calculations/2"
ROUNDING = {
    "decimal_places": 12,
    "mode": "half_away_from_zero",
    "exact_operations": ["sum", "difference", "product"],
}
REGISTRY = {
    "append": {"formula": "compatible rows stacked unchanged", "widget": True},
    "rescale.index_base": {"formula": "scale × value / base", "widget": True},
    "change.diff": {"formula": "to − from", "widget": False},
    "change.pct": {"formula": "100 × (to − from) / from", "widget": False},
    "select_point": {"formula": "exact requested period per series", "widget": False},
    "rank": {"formula": "competition rank over nonmissing values", "widget": False},
    "top_n": {"formula": "first n nonmissing rows in deterministic value order", "widget": False},
    "geo_difference": {"formula": "same-period left country minus right country", "widget": False},
    "ratio": {"formula": "base-scaled numerator / denominator", "widget": False},
    "share": {"formula": "100 × native member / published aggregate", "widget": False},
    "cagr": {"formula": "100 × ((end / start) ^ (basis / elapsed) − 1)", "widget": False},
    "window": {"formula": "complete trailing-period mean or sum", "widget": False},
    "roll_up": {"formula": "sum of four complete published quarters", "widget": False},
    "filter": {"formula": "explicit typed predicate; null never matches", "widget": False},
    "sort": {"formula": "stable typed ordering; null last", "widget": False},
    "aggregate": {"formula": "unweighted reporting-country statistic; never a total", "widget": False},
}
_STATUS = (
    "observed",
    "provisional",
    "estimated_publisher",
    "estimated_chart_read",
    "filled",
)
_NUMERIC = re.compile(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?\Z")
_PERIOD = {
    "A": re.compile(r"[0-9]{4}\Z"),
    "Q": re.compile(r"[0-9]{4}-Q[1-4]\Z"),
    "M": re.compile(r"[0-9]{4}-(0[1-9]|1[0-2])\Z"),
}
_CONTEXT_ROLES = {"corroboration", "definition_context", "link", "selection_context"}


def _json(value):
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    )


def _digest(value):
    return sha256(_json(value).encode()).hexdigest()


def result_hashes(result):
    """Stable execution hashes; elapsed timings are deliberately not content."""
    return {
        "value_hash": _digest(result["table"]),
        "lineage_hash": _digest(
            {"row_lineage": result["row_lineage"], "cell_lineage": result["cell_lineage"]}
            if "cell_lineage" in result else result["row_lineage"]
        ),
        "output_hash": _digest(
            {k: v for k, v in result.items() if k != "durations_ms"}
        ),
    }


def _validate(name, value):
    try:
        validator(name).validate(value)
    except ValidationError as exc:
        raise CalculationError(
            "INVALID_ARGUMENT",
            "Input does not match the frozen contract.",
            field=".".join(map(str, exc.absolute_path)) or None,
        ) from exc


def _decimal(value):
    if not isinstance(value, str) or len(value) > 256 or not _NUMERIC.fullmatch(value):
        raise CalculationError(
            "DECIMAL_COERCION",
            "Published values and numeric parameters require finite decimal strings.",
        )
    return Decimal(value)


def _lineage(items):
    return sorted(
        {_json(x): x for x in items}.values(),
        key=lambda x: (
            x["record_id"],
            x["role"],
            x["step_id"] or "",
            x["decision_id"] or "",
        ),
    )


def _role(items, role, step):
    return [
        dict(x, role=role, step_id=step)
        for x in items
        if x["role"] not in _CONTEXT_ROLES
    ]


@dataclass
class Source:
    """Resolved immutable handle data, with trusted catalogue/shape metadata.

    Row, Column and LineageInput are exactly C's shapes. This in-process adapter
    adds only the catalogue identities/key definitions needed by calculation guards.
    Callers resolve scope and complete pagination before constructing a Source.
    """

    table: list
    columns: list
    row_lineage: dict
    series_key: tuple
    row_key: tuple
    period_field: str
    value_field: str
    metric_id: str
    definition_id: str
    frequency: str
    # Trusted producers verify catalogue membership and member lineage against
    # the task manifest. No proof is inferred from flags or coverage weights.
    group_proofs: dict[str, GroupProof] | None = None
    cell_lineage: dict | None = None
    publisher_id: str | None = None
    binding_version_id: str | None = None
    dataset_id: str | None = None
    binding_id: str | None = None
    grain: str = 'series'
    ordered: bool = False
    caveats: tuple[str, ...] = ()
    relation: str | None = None

    def __post_init__(self):
        self.series_key = tuple(self.series_key)
        self.row_key = tuple(self.row_key)
        self.caveats = tuple(self.caveats)

    def with_result(self, result, *, value_field=None, shape=None):
        return replace(
            self,
            table=deepcopy(result["table"]),
            columns=deepcopy(result["columns"]),
            row_lineage=deepcopy(result["row_lineage"]),
            cell_lineage=deepcopy(result.get("cell_lineage")),
            value_field=shape.value_field if shape is not None else value_field or self.value_field,
            **(dict(frequency=shape.frequency,series_key=shape.series_key,row_key=shape.row_key,
                    metric_id=shape.metric_id,definition_id=shape.definition_id,
                    grain=shape.grain) if shape is not None else {}),
        )


def _result(source, diagnostics=(), coverage=(), durations=None):
    result = {
        "table": deepcopy(source.table),
        "columns": deepcopy(source.columns),
        "row_lineage": deepcopy(source.row_lineage),
        "diagnostics": list(diagnostics),
        "coverage": list(coverage),
        "executor_version": VERSION,
        "durations_ms": durations or {},
    }
    if source.cell_lineage is not None:
        result["cell_lineage"] = deepcopy(source.cell_lineage)
    return result


def _cell_inputs(source, row):
    """Retain precise cell edges when available; adapt older row-only handles."""
    if source.cell_lineage is not None:
        return deepcopy(source.cell_lineage[row["row_id"]])
    return {field: deepcopy(source.row_lineage[row["row_id"]]) for field in row["cells"]}


def _column(source, field):
    column = next((c for c in source.columns if c["name"] == field), None)
    if column is None:
        if field in ("average", "mean"):
            raise CalculationError(
                "AMBIGUOUS_AVERAGE",
                "Choose a published aggregate; means are unavailable in this cut.",
                field=field,
            )
        raise CalculationError(
            "COLUMN_NOT_AT_POSITION",
            "Column is not present at this step.",
            field=field,
            allowed_values=[c["name"] for c in source.columns],
        )
    return column


def _check_source_header(source):
    if not isinstance(source, Source):
        raise CalculationError("INVALID_ARGUMENT", "Expected a resolved Source.")
    if (
        not isinstance(source.table, list)
        or not isinstance(source.columns, list)
        or not isinstance(source.row_lineage, dict)
    ):
        raise CalculationError(
            "INVALID_ARGUMENT",
            "Source table, columns and lineage have invalid container types.",
        )
    if source.group_proofs is not None and not isinstance(source.group_proofs, dict):
        raise CalculationError("INVALID_ARGUMENT", "Group proofs must be a series-key map.")
    if len(source.table) > 50000:
        raise CalculationError(
            "ROW_LIMIT_EXCEEDED", "Stored inputs are bounded to 50,000 rows."
        )
    for col in source.columns:
        if not isinstance(col, dict):
            raise CalculationError(
                "INVALID_ARGUMENT", "Column metadata must be objects."
            )
        if col.get("scale_to_base") is not None:
            _decimal(col["scale_to_base"])
        if col.get("data_type") == "number":
            raise CalculationError(
                "DECIMAL_COERCION",
                "Binary floating point columns cannot enter a decimal chain.",
            )
        _validate("schema/column.schema.json", col)


def _check_source(source):
    _check_source_header(source)
    for row in source.table:
        if (
            not isinstance(row, dict)
            or not isinstance(row.get("values"), dict)
            or not isinstance(row.get("cells"), dict)
            or any(not isinstance(c, dict) for c in row["cells"].values())
        ):
            raise CalculationError(
                "INVALID_ARGUMENT", "Rows require value maps and cell objects."
            )
        for value in row.get("values", {}).values():
            if isinstance(value, (float, Decimal)):
                raise CalculationError(
                    "DECIMAL_COERCION", "Non-wire numeric value in the input table."
                )
        for value in row.get("cells", {}).values():
            if value.get("value") is not None:
                _decimal(value["value"])
    _validate("schema/execution.schema.json", _result(source))
    names = [c["name"] for c in source.columns]
    if len(set(names)) != len(names) or source.frequency not in _PERIOD:
        raise CalculationError(
            "INVALID_ARGUMENT",
            "Column names must be unique and frequency must be native A/Q/M.",
        )
    if not source.metric_id or not source.definition_id or not source.row_key:
        raise CalculationError(
            "INVALID_ARGUMENT", "Catalogue identity and observation keys are required."
        )
    for field in (
        *source.row_key,
        *source.series_key,
        source.period_field,
        source.value_field,
    ):
        _column(source, field)
    if _column(source, source.value_field)["data_type"] != "decimal":
        raise CalculationError(
            "DECIMAL_COERCION", "The selected measure must be a decimal column."
        )
    row_ids, keys = set(), set()
    for row in source.table:
        rid, vals = row["row_id"], row["values"]
        if set(vals) != set(names) or source.value_field not in row["cells"]:
            raise CalculationError(
                "INVALID_ARGUMENT",
                "Rows must supply the declared columns and measure cell.",
            )
        if any(
            c["data_type"] == "decimal" and c["name"] not in row["cells"]
            for c in source.columns
        ):
            raise CalculationError(
                "INVALID_ARGUMENT",
                "Every decimal column requires a value/status or missing-reason cell.",
            )
        if not set(row["cells"]) <= set(names):
            raise CalculationError(
                "INVALID_ARGUMENT", "Cell references an undeclared column."
            )
        for field, value in row["cells"].items():
            if vals[field] != value["value"]:
                raise CalculationError(
                    "INVALID_ARGUMENT", "Cell and row values disagree.", field=field
                )
        if not isinstance(vals[source.period_field], str) or not _PERIOD[
            source.frequency
        ].fullmatch(vals[source.period_field]):
            raise CalculationError(
                "INVALID_ARGUMENT",
                "Periods must use one native frequency.",
                field=source.period_field,
            )
        if any(vals[field] is None for field in (*source.row_key, *source.series_key)):
            raise CalculationError(
                "INVALID_ARGUMENT", "Observation and series keys cannot be null."
            )
        key = _json([vals[f] for f in source.row_key])
        if rid in row_ids or key in keys:
            raise CalculationError(
                "DUPLICATE_KEYS", "Duplicate row IDs or observation keys."
            )
        row_ids.add(rid)
        keys.add(key)
        if rid not in source.row_lineage:
            raise CalculationError(
                "INVALID_ARGUMENT", "Every row needs an explicit lineage entry."
            )
        if (
            any(v["value"] is not None for v in row["cells"].values())
            and not source.row_lineage[rid]
        ):
            raise CalculationError(
                "INVALID_ARGUMENT", "A value must have original record lineage."
            )
    if set(source.row_lineage) != row_ids:
        raise CalculationError(
            "INVALID_ARGUMENT", "Lineage must refer exactly to this table."
        )
    if source.cell_lineage is not None:
        if set(source.cell_lineage) != row_ids:
            raise CalculationError("INVALID_ARGUMENT", "Cell lineage must refer exactly to this table.")
        for row in source.table:
            rid = row["row_id"]
            lineage = source.cell_lineage[rid]
            if set(lineage) != set(row["cells"]):
                raise CalculationError("INVALID_ARGUMENT", "Every cell needs its own lineage entry.")
            row_edges = {_json(edge) for edge in source.row_lineage[rid]}
            for field, edges in lineage.items():
                if row["cells"][field]["value"] is not None and not edges:
                    raise CalculationError("INVALID_ARGUMENT", "Every value needs original cell lineage.")
                if not {_json(edge) for edge in edges} <= row_edges:
                    raise CalculationError("INVALID_ARGUMENT", "Cell lineage must be retained in row lineage.")


def lookup(source: Source, *, geo: str, period: str) -> dict:
    """Return one unchanged native row, including an explicit missing cell."""
    _check_source(source)
    if (source.frequency not in ("A", "Q") or source.series_key != ("geo",)
        or source.row_key != ("geo", "period") or source.period_field != "period"
        or source.value_field != "value" or not isinstance(period, str)
        or not _PERIOD[source.frequency].fullmatch(period)):
        raise CalculationError("INVALID_ARGUMENT", "Lookup requires one native country/period key.")
    rows = [row for row in source.table if row["values"]["geo"] == geo and row["values"]["period"] == period]
    if len(rows) != 1:
        raise CalculationError("INVALID_ARGUMENT", "Lookup requires exactly one matching native row.")
    row = rows[0]
    cell = row["cells"]["value"]
    if cell["value"] is not None and (cell["value_status"] not in ("observed", "provisional", "estimated_publisher")
                                    or "derived" in cell["cell_flags"] or not row["evidence_ids"]):
        raise CalculationError("INVALID_ARGUMENT", "Lookup requires an attributed native publisher value.")
    return deepcopy(row)


def _per(source, fields):
    fields = tuple(fields or source.series_key)
    for field in fields:
        _column(source, field)
    if len(set(fields)) != len(fields) or set(fields) != set(source.series_key):
        raise CalculationError(
            "INVALID_ARGUMENT",
            "Use the declared series key to avoid mixing observations.",
            field="per",
            allowed_values=source.series_key,
        )
    return fields


def _groups(source, fields):
    result = {}
    for row in source.table:
        key = _json({f: row["values"][f] for f in fields})
        result.setdefault(key, []).append(row)
    for rows in result.values():
        periods = [r["values"][source.period_field] for r in rows]
        if len(set(periods)) != len(periods):
            raise CalculationError(
                "DUPLICATE_KEYS", "More than one observation for a series and period."
            )
    return result


def _group_scope(source, key, rows, periods, field):
    proof = (source.group_proofs or {}).get(key)
    partial = any("partial" in r["cells"][field]["cell_flags"] for r in rows)
    if proof is None and not partial:
        return None
    result = classify_group(proof, periods)
    if proof is not None and (not isinstance(proof, dict) or proof.get("definition_id") != source.definition_id):
        return dict(result, scope="unsupported", label="Group definition differs from source.")
    if partial and result["scope"] == "whole":
        return dict(result, scope="unsupported", label="Partial flags contradict whole-group proof.")
    return result


def _merge_group_proofs(left, right):
    merged = deepcopy(left or {})
    for key, proof in (right or {}).items():
        if key not in merged:
            merged[key] = deepcopy(proof)
            continue
        prior = merged[key]
        if (not isinstance(prior, dict) or not isinstance(proof, dict)
                or any(prior.get(k) != proof.get(k) for k in ("origin", "definition_id", "published_series_id"))):
            raise CalculationError("DEFINITION_DIFFERS", "Appended group proofs differ.")
        for field in ("expected_member_ids", "observed_member_ids"):
            if not isinstance(prior.get(field), dict) or not isinstance(proof.get(field), dict):
                raise CalculationError("PARTIAL_ENDPOINT", "Invalid group membership proof.")
            for period, members in proof[field].items():
                if period in prior[field] and prior[field][period] != members:
                    raise CalculationError("DEFINITION_DIFFERS", "Appended membership proofs conflict.")
                prior[field][period] = deepcopy(members)
    return merged or None


def _display_groups(source):
    """Enforce the display floor even on an empty chain or an append-only view."""
    result, diagnostics = deepcopy(source), []
    for key, rows in _groups(result, result.series_key).items():
        scope = _group_scope(result, key, rows,
                             [r["values"][result.period_field] for r in rows], result.value_field)
        if scope is None:
            continue
        below_floor = any(c["observed"] * 3 < c["expected"] * 2 for c in scope["coverage"].values())
        if scope["scope"] == "unsupported" and not below_floor:
            raise CalculationError("PARTIAL_ENDPOINT", scope["label"])
        for row in rows:
            cell = row["cells"][result.value_field]
            if cell["value"] is None:
                continue
            if below_floor:
                row["values"][result.value_field] = None
                cell.update(value=None, value_status=None, cell_flags=[], missing_reason="below_coverage_floor",
                            missing_detail=scope["label"])
            elif scope["scope"] == "matched":
                cell["cell_flags"] = sorted(set(cell["cell_flags"]) | {"partial"})
        code = "BELOW_COVERAGE_FLOOR" if below_floor else "MATCHED_GROUP" if scope["scope"] == "matched" else "WHOLE_GROUP"
        diagnostics.append(_diagnostic(code, scope["label"], None, [r["row_id"] for r in rows]))
    return result, diagnostics


def _inputs(source, fields, field, *, slot=0, eligible=None):
    for ordinal, row in enumerate(source.table):
        key = _json({f: row["values"][f] for f in fields})
        if eligible is None or key in eligible:
            yield (
                slot,
                ordinal,
                row["row_id"],
                key,
                row["values"][source.period_field],
                row["cells"][field]["value"],
            )


def _diagnostic(code, message, step, ids):
    return {
        "code": code,
        "message": message,
        "step_id": step,
        "affected_count": len(ids),
        "row_ids": ids[:256],
    }


def _derived_cell(value, cells, *, across_break=False):
    flags = set().union(*(set(c["cell_flags"]) for c in cells)) | {"derived"}
    if across_break:
        flags.add("break")
    return {
        "value": value,
        "value_status": max((c["value_status"] for c in cells), key=_STATUS.index),
        "cell_flags": sorted(flags),
        "missing_reason": None,
        "missing_detail": None,
        "flags": sorted(set().union(*(set(c["flags"]) for c in cells))),
    }


def _period_number(period, frequency):
    year = int(period[:4])
    return (
        year
        if frequency == "A"
        else year * 4 + int(period[-1]) - 1
        if frequency == "Q"
        else year * 12 + int(period[-2:]) - 1
    )


class Executor:
    def __init__(self, connection):
        self._engine = PostgresTemplates(connection)

    def execute_operation(self, op, source, params, *, facts=None):
        """Execute one registry operation with columns and per-cell lineage.

        Cross-section operations need no database connection. Append takes two
        Sources as a list; other operations take one. Continue a chain through
        ``source.with_result(result, value_field=...)`` for a changed measure.
        The legacy widget ``execute`` and three-item ``run_op`` APIs remain valid.
        """
        inputs = deepcopy(source if isinstance(source, list) else [source])
        for item in inputs:
            _check_source(item)
            item.cell_lineage = {row["row_id"]: _cell_inputs(item, row) for row in item.table}
        from .arithmetic import OPERATIONS, run
        if op in OPERATIONS:
            current, diagnostics = run(op, tuple(inputs), params, self._engine, facts=facts)
            refused = []
        else:
            current, diagnostics, refused, _ = self._validated_run(op, inputs, params)
        current, group_diagnostics = _display_groups(current)
        diagnostics.extend(item for item in group_diagnostics if item not in diagnostics)
        diagnostics.extend(_diagnostic(item["reason"], item["detail"], params["id"], []) for item in refused)
        _check_source(current)
        result = _result(current, diagnostics)
        _validate("schema/execution.schema.json", result)
        return result

    def _validated_run(self, op, inputs, params):
        if not isinstance(params, dict) or not isinstance(inputs, list):
            raise CalculationError(
                "INVALID_ARGUMENT", "Expected parameter object and resolved input list."
            )
        if op in ("append", "rescale.index_base"):
            if op == "rescale.index_base" and params.get("method") != "index_base":
                raise CalculationError(
                    "UNSUPPORTED_FEATURE", "Only index-to-base is enabled."
                )
            if op == "rescale.index_base":
                _decimal(params.get("scale"))
            _validate("schema/widget.schema.json#/$defs/Step", params)
            if params["op"] != ("append" if op == "append" else "rescale"):
                raise CalculationError(
                    "INVALID_ARGUMENT", "Registry operation and step disagree."
                )
        elif op in ("change.diff", "change.pct"):
            arguments = {k: v for k, v in params.items() if k != "id"}
            _validate("tools/analyze.model.schema.json", arguments)
            if arguments["recipe"] != (
                "difference" if op == "change.diff" else "percent_change"
            ):
                raise CalculationError(
                    "INVALID_ARGUMENT", "Registry operation and recipe disagree."
                )
        if not isinstance(params.get("id"), str) or not 1 <= len(params["id"]) <= 120:
            raise CalculationError("INVALID_ARGUMENT", "A bounded step ID is required.")
        return self._run(op, inputs, params)

    def run_op(self, op, inputs, params, *, facts=None):
        """Engine-neutral (table, row_lineage, cell_diagnostics) registry port."""
        from .arithmetic import OPERATIONS, run
        if op in OPERATIONS:
            prepared=deepcopy(inputs)
            for item in prepared:
                _check_source(item)
                item.cell_lineage={r['row_id']:_cell_inputs(item,r) for r in item.table}
            source,diagnostics=run(op,tuple(prepared),params,self._engine,facts=facts)
            refused=[]
        else:
            source, diagnostics, refused, _ = self._validated_run(op, inputs, params)
        source, display_diagnostics = _display_groups(source)
        diagnostics.extend(d for d in display_diagnostics
                           if not any(old["code"] == d["code"] and old["message"] == d["message"] for old in diagnostics))
        diagnostics += [
            _diagnostic(r["reason"], r["detail"], params["id"], []) for r in refused
        ]
        return source.table, source.row_lineage, diagnostics

    def _run(self, op, inputs, params):
        if op not in REGISTRY:
            raise CalculationError(
                "UNSUPPORTED_FEATURE", "Calculation is outside the enabled registry."
            )
        if any(not isinstance(s, Source) for s in inputs):
            raise CalculationError(
                "INVALID_ARGUMENT", "Registry inputs must be resolved Sources."
            )
        if len(inputs) != (2 if op == "append" else 1):
            raise CalculationError(
                "INVALID_ARGUMENT", "Wrong number of calculation inputs."
            )
        if op in ("select_point", "rank", "top_n"):
            from .cross_section import run

            result, diagnostics = run(op, inputs[0], params)
            return result, diagnostics, [], {}
        if op == "append":
            result, diag = self._append(inputs, params)
            return result, diag, [], {}
        if op == "rescale.index_base":
            result, diag = self._index(inputs[0], params)
            return result, diag, [], {}
        return self._change(inputs[0], params, op)

    def execute(self, spec_steps, sources, params=None):
        """Apply frozen Step objects in supplied order; disabled steps have no effect.

        source_id names an immutable starting source, or an earlier step ID. Repeated
        source_id continues that source's chain. The last enabled step is returned.
        No source, result, widget or caller transaction is mutated.
        """
        if (
            not isinstance(spec_steps, list)
            or len(spec_steps) > 256
            or not isinstance(sources, dict)
            or not sources
        ):
            raise CalculationError(
                "INVALID_ARGUMENT", "Expected a bounded step list and resolved sources."
            )
        if params:
            raise CalculationError(
                "INVALID_ARGUMENT", "No additional executor parameters are enabled."
            )
        states, ids, diagnostics, durations = dict(sources), set(), [], {}
        current = None
        for step in spec_steps:
            if not isinstance(step, dict):
                raise CalculationError("INVALID_ARGUMENT", "Steps must be objects.")
            if step.get("op") not in ("append", "rescale"):
                raise CalculationError(
                    "UNSUPPORTED_FEATURE",
                    "Only append and index-to-base widget steps are enabled.",
                )
            if step.get("op") == "rescale":
                _decimal(step.get("scale"))
            _validate("schema/widget.schema.json#/$defs/Step", step)
            if step["id"] in ids or step["id"] in sources:
                raise CalculationError(
                    "INVALID_ARGUMENT",
                    "Step IDs must be unique and distinct from source IDs.",
                )
            ids.add(step["id"])
            if step["source_id"] not in states:
                raise CalculationError(
                    "ITEM_NOT_FOUND",
                    "Source is not available at this step.",
                    field="source_id",
                )
            if not step["enabled"]:
                continue
            inputs = [states[step["source_id"]]]
            if step["op"] == "append":
                if step["right_source"] not in states:
                    raise CalculationError(
                        "ITEM_NOT_FOUND",
                        "Append source is not available.",
                        field="right_source",
                    )
                inputs.append(states[step["right_source"]])
            start = monotonic_ns()
            op = "append" if step["op"] == "append" else "rescale.index_base"
            current, diag, _, _ = self._run(op, inputs, step)
            durations[step["id"]] = (monotonic_ns() - start) // 1000000
            diagnostics.extend(diag)
            states[step["source_id"]] = states[step["id"]] = current
        if current is None:
            if len(sources) != 1:
                raise CalculationError(
                    "INVALID_ARGUMENT", "An empty chain requires exactly one source."
                )
            current = next(iter(sources.values()))
            _check_source(current)
        current, display_diagnostics = _display_groups(current)
        diagnostics.extend(d for d in display_diagnostics
                           if not any(old["code"] == d["code"] and old["message"] == d["message"] for old in diagnostics))
        result = _result(
            current, diagnostics, coverage=self._coverage(current), durations=durations
        )
        _validate("schema/execution.schema.json", result)
        return result

    def _append(self, inputs, params):
        if len(inputs) != 2:
            raise CalculationError("INVALID_ARGUMENT", "Append requires two sources.")
        left, right = inputs
        for source in inputs:
            _check_source_header(source)
        # Compare catalogue identities before interpreting periods on either side.
        for field in ("metric_id", "definition_id", "frequency"):
            if getattr(left, field) != getattr(right, field):
                raise CalculationError(
                    "DEFINITION_DIFFERS",
                    "Append requires identical catalogue definitions.",
                    field=field,
                )
        if (left.series_key, left.row_key, left.period_field, left.value_field) != (
            right.series_key,
            right.row_key,
            right.period_field,
            right.value_field,
        ):
            raise CalculationError(
                "DEFINITION_DIFFERS",
                "Append requires identical observation and series keys.",
            )
        if [c["name"] for c in left.columns] != [c["name"] for c in right.columns]:
            raise CalculationError("INVALID_ARGUMENT", "Append columns differ.")
        for a, b in zip(left.columns, right.columns):
            for field in ("unit_code", "unit_dimension", "scale_to_base", "currency"):
                if a[field] != b[field]:
                    raise CalculationError(
                        "UNITS_DIFFER",
                        "Append requires identical units and scales.",
                        field=field,
                    )
            for field in (
                "price_basis",
                "adjustment",
                "measure_kind",
                "base_period",
                "data_type",
                "time_rollup",
                "geo_rollup",
                "additive_axes",
            ):
                if a[field] != b[field]:
                    raise CalculationError(
                        "DEFINITION_DIFFERS",
                        "Append measure definitions differ.",
                        field=field,
                    )
        for source in inputs:
            _check_source(source)
        combined = replace(
            left,
            table=deepcopy(left.table + right.table),
            row_lineage={**deepcopy(left.row_lineage), **deepcopy(right.row_lineage)},
            group_proofs=_merge_group_proofs(left.group_proofs, right.group_proofs),
            cell_lineage=(
                {row["row_id"]: _cell_inputs(item, row) for item in inputs for row in item.table}
                if any(item.cell_lineage is not None for item in inputs) else None
            ),
        )
        _check_source(combined)
        rows = [
            *_inputs(left, left.series_key, left.value_field),
            *_inputs(right, right.series_key, right.value_field, slot=1),
        ]
        order = self._engine.append(rows)
        lookup = {
            (slot, r["row_id"]): r for slot, s in enumerate(inputs) for r in s.table
        }
        combined.table = [deepcopy(lookup[key]) for key in order]
        statuses = {
            r["cells"][combined.value_field]["value_status"]
            for r in combined.table
            if r["cells"][combined.value_field]["value"] is not None
        }
        diagnostics = []
        if len(statuses) > 1:
            diagnostics.append(
                _diagnostic(
                    "MIXED_STATUSES",
                    "Appended rows retain their different publisher statuses.",
                    params["id"],
                    [r["row_id"] for r in combined.table],
                )
            )
        return combined, diagnostics

    def _index(self, source, params):
        _check_source(source)
        field, out = params["field"], params["as"]
        col = _column(source, field)
        if col["data_type"] != "decimal":
            raise CalculationError(
                "DECIMAL_COERCION", "Index requires a decimal measure.", field=field
            )
        if out in {c["name"] for c in source.columns} and out != field:
            raise CalculationError(
                "INVALID_ARGUMENT", "Output column already exists.", field="as"
            )
        fields = _per(source, params["per"])
        if params["basis"] != "period" or params["base_item"] is not None:
            raise CalculationError(
                "UNSUPPORTED_FEATURE", "Only an explicit period base is enabled."
            )
        base = params["base_period"]
        if (
            params["order_by"] != source.period_field
            or not isinstance(base, str)
            or not _PERIOD[source.frequency].fullmatch(base)
        ):
            raise CalculationError(
                "INVALID_ARGUMENT",
                "An exact base period of the source frequency is required.",
                field="base_period",
            )
        _decimal(params["scale"])
        groups = _groups(source, fields)
        scopes = {}
        for key, rows in groups.items():
            scopes[key] = _group_scope(source, key, rows,
                                      [r["values"][source.period_field] for r in rows], field)
            if scopes[key] and scopes[key]["scope"] == "unsupported":
                raise CalculationError("PARTIAL_ENDPOINT", scopes[key]["label"])
            bases = [r for r in rows if r["values"][source.period_field] == base]
            if not bases or bases[0]["cells"][field]["value"] is None:
                raise CalculationError(
                    "BASE_MISSING",
                    "Exact base is missing for " + key,
                    field="base_period",
                )
            if _decimal(bases[0]["cells"][field]["value"]).is_zero():
                raise CalculationError(
                    "BASE_ZERO", "Exact base is zero for " + key, field="base_period"
                )
        computed = self._engine.calculate(
            "rescale.index_base",
            _inputs(source, fields, field),
            {"scale": params["scale"], "base": base},
        )
        result = deepcopy(source)
        column = deepcopy(col)
        column.update(
            name=out,
            label=f"index, {base} = {params['scale']}",
            measure_kind="index",
            unit_code="index",
            unit_dimension="dimensionless",
            scale_to_base="1",
            base_period=base,
            currency=None,
            time_rollup="none",
            geo_rollup="none",
            additive_axes=[],
        )
        result.columns = [c for c in result.columns if c["name"] != out] + [column]
        result.value_field = out
        original = {r["row_id"]: r for r in source.table}
        result.table, result.row_lineage = [], {}
        if source.cell_lineage is not None:
            result.cell_lineage = {}
        mixed = []
        for rid, value, input_ids in computed:
            row = deepcopy(original[rid])
            own, base_row = (original[x] for x in input_ids)
            own_cell, base_cell = own["cells"][field], base_row["cells"][field]
            line = deepcopy(source.row_lineage[rid])
            cell_inputs = _cell_inputs(source, own)
            output_edges = deepcopy(cell_inputs[field])
            if own_cell["value"] is None:
                derived = deepcopy(
                    own_cell
                )  # PD-R unchanged gap, with original provenance only.
            else:
                interval = self._breaks(
                    source,
                    groups[_json({f: own["values"][f] for f in fields})],
                    field,
                    base,
                    own["values"][source.period_field],
                )
                derived = _derived_cell(
                    value, [own_cell, base_cell], across_break=bool(interval)
                )
                scope = scopes[_json({f: own["values"][f] for f in fields})]
                if scope and scope["scope"] == "matched":
                    derived["cell_flags"] = sorted(set(derived["cell_flags"]) | {"partial"})
                if own_cell["value_status"] != base_cell["value_status"]:
                    mixed.append(rid)
                base_line = source.row_lineage[base_row["row_id"]]
                base_edges = _cell_inputs(source, base_row)[field]
                output_edges += (
                    deepcopy(base_edges)
                    + _role(cell_inputs[field], "value", params["id"])
                    + _role(base_edges, "base", params["id"])
                )
                line += (
                    deepcopy(base_line)
                    + _role(source.row_lineage[rid], "value", params["id"])
                    + _role(base_line, "base", params["id"])
                )
                evidence = set(row["evidence_ids"]) | set(base_row["evidence_ids"])
                for context in interval:
                    output_edges += _role(_cell_inputs(source, context)[field], "selection_context", params["id"])
                    line += _role(
                        source.row_lineage[context["row_id"]],
                        "selection_context",
                        params["id"],
                    )
                    evidence.update(context["evidence_ids"])
                row["evidence_ids"] = sorted(evidence)
            row["values"][out] = derived["value"]
            row["cells"][out] = derived
            result.table.append(row)
            result.row_lineage[rid] = _lineage(line)
            if result.cell_lineage is not None:
                result.cell_lineage[rid] = {**cell_inputs, out: _lineage(output_edges)}
        diag = (
            [
                _diagnostic(
                    "MIXED_STATUSES",
                    "Index inputs have different statuses; weakest wins.",
                    params["id"],
                    mixed,
                )
            ]
            if mixed
            else []
        )
        diag.extend(_diagnostic("MATCHED_GROUP" if scope["scope"] == "matched" else "WHOLE_GROUP",
                                scope["label"], params["id"], [r["row_id"] for r in groups[key]])
                    for key, scope in scopes.items() if scope)
        return result, diag

    @staticmethod
    def _breaks(source, rows, field, start, end):
        lo, hi = sorted((start, end))
        return [
            r
            for r in rows
            if lo < r["values"][source.period_field] <= hi
            and "break" in r["cells"][field]["cell_flags"]
        ]

    def _change(self, source, params, op):
        _check_source(source)
        fields = _per(source, params["per"])
        start, end = params["from_period"], params["to_period"]
        if (
            any(
                not isinstance(p, str) or not _PERIOD[source.frequency].fullmatch(p)
                for p in (start, end)
            )
            or start == end
        ):
            raise CalculationError(
                "INVALID_ARGUMENT",
                "Span must have distinct periods of the native frequency.",
            )
        groups = _groups(source, fields)
        eligible, refused, scopes = {}, [], {}
        field = source.value_field
        for key, rows in sorted(groups.items()):
            by_period = {r["values"][source.period_field]: r for r in rows}
            pair = [by_period.get(start), by_period.get(end)]
            scope = _group_scope(source, key, [r for r in pair if r], (start, end), field)
            scopes[key] = scope
            reason = None
            if any(r is None or r["cells"][field]["value"] is None for r in pair):
                reason = "ENDPOINT_MISSING"
            elif scope and scope["scope"] == "unsupported":
                reason = "PARTIAL_ENDPOINT"
            elif (
                op == "change.pct"
                and _decimal(pair[0]["cells"][field]["value"]).is_zero()
            ):
                reason = "BASE_ZERO"
            if reason:
                missing = [
                    p
                    + ":"
                    + (
                        r["cells"][field]["missing_reason"] or reason
                        if r
                        else "not_observed"
                    )
                    for p, r in zip((start, end), pair)
                    if r is None or r["cells"][field]["value"] is None
                ]
                refused.append(
                    {
                        "series": json.loads(key),
                        "reason": reason,
                        "detail": "; ".join(missing) or reason,
                    }
                )
            else:
                eligible[key] = pair
        computed = self._engine.calculate(
            op,
            _inputs(source, fields, field, eligible=eligible),
            {"start": start, "end": end},
        )
        out = "difference" if op == "change.diff" else "percent_change"
        result = deepcopy(source)
        result.table, result.row_lineage = [], {}
        if source.cell_lineage is not None:
            result.cell_lineage = {}
        column = deepcopy(_column(source, field))
        column.update(name=out, label=out)
        if op == "change.pct":
            column.update(
                unit_code="percent",
                unit_dimension="dimensionless",
                scale_to_base="0.01",
                measure_kind="rate",
                currency=None,
                additive_axes=[],
                time_rollup="none",
                geo_rollup="none",
                base_period=None,
            )
        result.columns = [c for c in source.columns if c["name"] != out] + [column]
        result.value_field = out
        by_id = {r["row_id"]: r for r in source.table}
        mixed = []
        for rid, value, ids in computed:
            first, last = (by_id[i] for i in ids)
            key = _json({f: last["values"][f] for f in fields})
            breaks = self._breaks(source, groups[key], field, start, end)
            row = deepcopy(last)
            cell = _derived_cell(
                value,
                [first["cells"][field], last["cells"][field]],
                across_break=bool(breaks),
            )
            if scopes[key] and scopes[key]["scope"] == "matched":
                cell["cell_flags"] = sorted(set(cell["cell_flags"]) | {"partial"})
            row["values"][out] = value
            row["cells"][out] = cell
            lineage = []
            output_edges = []
            for r in (first, last):
                line = source.row_lineage[r["row_id"]]
                lineage += deepcopy(line) + _role(line, "endpoint", params["id"])
                edges = _cell_inputs(source, r)[field]
                output_edges += edges + _role(edges, "endpoint", params["id"])
            if op == "change.pct":
                output_edges += _role(_cell_inputs(source, first)[field], "base", params["id"])
                lineage += _role(
                    source.row_lineage[first["row_id"]], "base", params["id"]
                )
            evidence = set(first["evidence_ids"]) | set(last["evidence_ids"])
            for context in breaks:
                output_edges += _role(_cell_inputs(source, context)[field], "selection_context", params["id"])
                lineage += _role(
                    source.row_lineage[context["row_id"]],
                    "selection_context",
                    params["id"],
                )
                evidence.update(context["evidence_ids"])
            row["evidence_ids"] = sorted(evidence)
            result.table.append(row)
            result.row_lineage[rid] = _lineage(lineage)
            if result.cell_lineage is not None:
                result.cell_lineage[rid] = {**_cell_inputs(source, last), out: _lineage(output_edges)}
            if (
                first["cells"][field]["value_status"]
                != last["cells"][field]["value_status"]
            ):
                mixed.append(rid)
        diagnostics = (
            [
                _diagnostic(
                    "MIXED_STATUSES",
                    "Endpoint statuses differ; weakest wins.",
                    params["id"],
                    mixed,
                )
            ]
            if mixed
            else []
        )
        diagnostics.extend(_diagnostic("MATCHED_GROUP" if scopes[key]["scope"] == "matched" else "WHOLE_GROUP",
                                        scopes[key]["label"], params["id"], [r["row_id"] for r in pair])
                           for key, pair in eligible.items() if scopes[key])
        return result, diagnostics, refused, eligible

    def analyze(self, source, arguments):
        _validate("tools/analyze.model.schema.json", arguments)
        op = "change.diff" if arguments["recipe"] == "difference" else "change.pct"
        params = dict(arguments, id="analyze:" + arguments["recipe"])
        result, diagnostics, refused, eligible = self._run(op, [source], params)
        fields = _per(source, arguments["per"])
        rows = []
        for row in result.table:
            key = _json({f: row["values"][f] for f in fields})
            pair = eligible[key]
            rows.append(dict(row, input_row_ids=[r["row_id"] for r in pair]))
        return {
            "recipe": arguments["recipe"],
            "formula": REGISTRY[op]["formula"],
            "rows": rows,
            "refused": refused,
            "rounding": deepcopy(ROUNDING),
            "row_lineage": result.row_lineage,
            "diagnostics": diagnostics,
        }

    def _coverage(self, source):
        groups = _groups(source, source.series_key)
        if len(groups) > 1000:
            raise CalculationError(
                "ROW_LIMIT_EXCEEDED",
                "The execution coverage contract allows at most 1,000 series.",
            )
        result = []
        for key, rows in sorted(groups.items()):
            cells = {
                r["values"][source.period_field]: r["cells"][source.value_field]
                for r in rows
            }
            first, last = min(cells), max(cells)
            nonapplicable = sorted(
                p for p, c in cells.items() if c["missing_reason"] == "not_applicable"
            )
            excluded = sum(
                c["missing_reason"] in ("outside_span", "not_applicable")
                for c in cells.values()
            )
            expected = (
                _period_number(last, source.frequency)
                - _period_number(first, source.frequency)
                + 1
                - excluded
            )
            observed = sum(c["value"] is not None for c in cells.values())
            missing = []
            for number in range(
                _period_number(first, source.frequency),
                _period_number(last, source.frequency) + 1,
            ):
                if source.frequency == "A":
                    period = f"{number:04}"
                elif source.frequency == "Q":
                    period = f"{number // 4:04}-Q{number % 4 + 1}"
                else:
                    period = f"{number // 12:04}-{number % 12 + 1:02}"
                c = cells.get(period)
                if (
                    c is None
                    or c["value"] is None
                    and c["missing_reason"] not in ("outside_span", "not_applicable")
                ):
                    missing.append(period)
            result.append(
                {
                    "scope": "series:" + _digest(json.loads(key))[:32],
                    "observed": observed,
                    "expected": expected,
                    "fraction": None,
                    "weight_fraction": None,
                    "missing_members": missing[:256],
                    "not_applicable_members": nonapplicable[:256],
                    "observed_periods": observed,
                    "expected_periods": expected,
                    "method": "period",
                    "floor": "2/3",
                }
            )
            scope = _group_scope(source, key, rows, cells, source.value_field)
            if scope and scope["coverage"]:
                members = scope["coverage"][first]
                result.append({
                    "scope": "group:" + _digest(json.loads(key))[:32],
                    "observed": members["observed"], "expected": members["expected"],
                    "fraction": members["fraction"], "weight_fraction": None,
                    "missing_members": members["missing_members"], "not_applicable_members": [],
                    "observed_periods": observed, "expected_periods": expected,
                    "method": "count", "floor": "2/3",
                })
        if len(result) > 1000:
            raise CalculationError("ROW_LIMIT_EXCEEDED", "Coverage exceeds 1,000 entries.")
        fractions = (
            self._engine.fractions([(c["observed"], c["expected"]) for c in result])
            if result
            else []
        )
        for coverage, fraction in zip(result, fractions):
            coverage["fraction"] = fraction
        return result

    def summary(self, source, *, from_period, to_period):
        _check_source(source)
        source, _ = _display_groups(source)
        arguments = {
            "handle": "summary",
            "left_row_id": None,
            "right_row_id": None,
            "from_period": from_period,
            "to_period": to_period,
            "base_period": None,
            "per": [],
        }
        difference = self.analyze(source, dict(arguments, recipe="difference"))
        percent = self.analyze(source, dict(arguments, recipe="percent_change"))
        series = []
        lower, upper = sorted((from_period, to_period))
        for key, rows in sorted(_groups(source, source.series_key).items()):
            selected = [
                r
                for r in rows
                if lower <= r["values"][source.period_field] <= upper
            ]
            by_period = {r["values"][source.period_field]: r for r in selected}
            counts = {
                status: sum(
                    r["cells"][source.value_field]["value_status"] == status
                    for r in selected
                )
                for status in _STATUS
            }
            excluded = sum(
                r["cells"][source.value_field]["missing_reason"]
                in ("not_applicable", "outside_span")
                for r in selected
            )
            expected = (
                _period_number(upper, source.frequency)
                - _period_number(lower, source.frequency)
                + 1
                - excluded
            )
            observed = sum(counts.values())

            def endpoint(period, by_period=by_period):
                row = by_period.get(period)
                value = (
                    deepcopy(row["cells"][source.value_field])
                    if row
                    else {
                        "value": None,
                        "value_status": None,
                        "cell_flags": [],
                        "missing_reason": "not_observed",
                        "missing_detail": "Requested endpoint is absent.",
                        "flags": [],
                    }
                )
                return {
                    "period": period,
                    "cell": value,
                    "row_id": row["row_id"] if row else None,
                }

            series.append(
                {
                    "series": json.loads(key),
                    "first": endpoint(from_period),
                    "last": endpoint(to_period),
                    "observed": observed,
                    "expected": expected,
                    "missing": expected - observed,
                    "counts": counts,
                }
            )
        return {
            "series": series,
            "difference": difference,
            "percent_change": percent,
            "rounding": deepcopy(ROUNDING),
        }
