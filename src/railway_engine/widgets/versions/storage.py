"""W's adapter over S's scoped functions and V's resolved Source."""

from copy import deepcopy
from dataclasses import asdict, dataclass
from datetime import UTC, datetime

from psycopg.errors import InsufficientPrivilege

from railway_engine.calculations import CalculationError, Source

from .patches import digest, validate


def utc(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


@dataclass
class Resolved:
    source: Source
    descriptor: dict
    citations: dict
    record_values: dict


def read_complete(store, context, handle):
    first = store.read_result(context, handle)
    if first["status"] not in ("success", "partial"):
        raise CalculationError(
            "INVALID_ARGUMENT", "Only successful stored results can feed a widget."
        )
    if first.get("limitations") or not isinstance(first["data"], list):
        raise CalculationError(
            "UNSUPPORTED_FEATURE", "This result needs an external artifact reader."
        )
    rows, page = list(first["data"]), first
    while not page["complete"]:
        offset = page["next_offset"]
        if offset is None or offset != len(rows):
            raise CalculationError(
                "INVALID_ARGUMENT", "Result pagination is incomplete."
            )
        page = store.read_result(context, handle, offset)
        rows.extend(page["data"])
    if len(rows) != first["row_count"]:
        raise CalculationError(
            "INVALID_ARGUMENT", "Stored row count differs from complete result."
        )
    first["data"] = rows
    return first


def load_source(store, context, handle, source_id):
    result = read_complete(store, context, handle)
    if result['kind'] == 'passage_window':
        from railway_engine.tools.workspace.document_checks import passage_source
        return passage_source(result,source_id)
    extra = result["render_tables"]
    metadata = extra.get("source_metadata")
    if not metadata:
        # Non-numerical direct projections need no inferred statistical definition.
        if any(c["data_type"] == "decimal" for c in result["columns"]):
            raise CalculationError(
                "INVALID_ARGUMENT",
                "The producer must supply resolved catalogue metadata.",
            )
        metadata = {
            "series_key": [],
            "row_key": [],
            "period_field": "",
            "value_field": "",
            "metric_id": "",
            "definition_id": "",
            "frequency": "A",
        }
    lineage = extra.get("row_lineage")
    if lineage is None:
        lineage = {r["row_id"]: [] for r in result["data"]}
        for edge in store.result_lineage(context, handle):
            usage = {
                "record_id": edge["input_record_id"],
                "role": edge["role"],
                "step_id": edge["step_id"],
                "decision_id": edge["decision_id"],
            }
            if usage not in lineage[edge["output_row_key"]]:
                lineage[edge["output_row_key"]].append(usage)
    try:
        source = Source(
            table=result["data"],
            columns=result["columns"],
            row_lineage=lineage,
            **metadata,
        )
    except TypeError as exc:
        raise CalculationError(
            "INVALID_ARGUMENT", "Stored source metadata is incomplete."
        ) from exc
    query = extra.get("query_ref") or {
        "tool": "render_widget",
        "arguments": {"handle": handle, "preset": "table", "title": None},
    }
    citations = {c["evidence_id"]: c for c in extra.get("citations", [])}
    record_values = deepcopy(extra.get("record_values", {}))
    for row in source.table:
        cell = row["cells"].get(source.value_field, {})
        for usage in source.row_lineage.get(row["row_id"], []):
            if usage["step_id"] is None and usage["role"] == "value":
                record_values.setdefault(
                    usage["record_id"],
                    {
                        "value": cell.get("value"),
                        "status": cell.get("value_status"),
                        "evidence_ids": row["evidence_ids"],
                    },
                )
    descriptor = {
        "id": source_id,
        "handle": handle,
        "label": extra.get("label", result["kind"]),
        "query_ref": query,
        "known_from": max(
            (c["known_from"] for c in citations.values()),
            default=utc(result["source_asof"]),
        ),
        "snapshot_hash": digest(asdict(source)),
    }
    return Resolved(source, descriptor, citations, record_values)


def project_lineage(execution, step_order=()):
    """S's index is row-level ('*'); complete step usages stay in the execution."""
    edges = {}
    order = {step_id: index for index, step_id in enumerate(step_order)}

    def rank(step_id):
        return (order.get(step_id, -1), step_id or "")

    for row_id, usages in execution["row_lineage"].items():
        for usage in usages:
            key = (row_id, usage["record_id"], usage["role"])
            prior = edges.get(key)
            if prior and prior["decision_id"] != usage["decision_id"]:
                raise CalculationError(
                    "INVALID_ARGUMENT", "Conflicting link decisions in lineage."
                )
            edge = {
                "output_row_key": row_id,
                "output_column": "*",
                "input_record_id": usage["record_id"],
                "role": usage["role"],
                "decision_id": usage["decision_id"],
                "step_id": usage["step_id"],
            }
            # Deterministic last consuming step; never drop the full execution usages.
            if prior is None or rank(usage["step_id"]) > rank(prior["step_id"]):
                edges[key] = edge
    return [edges[k] for k in sorted(edges)]


def find_render(store, context, payload, lineage):
    """Probe S's partial-envelope retry inside an always-rolled-back savepoint.

    If the request already committed, S returns its existing handle. Otherwise
    S creates a tentative result, which the savepoint removes. Only the former
    handle survives the rollback. This needs no unscoped lookup or extra grant.
    The output and lineage digest are deterministic; volatile metadata is omitted.
    """
    probe = {
        k: payload[k]
        for k in (
            "kind",
            "normalised_args",
            "source_time_basis",
            "engine_version",
            "status",
            "row_count",
            "output",
        )
    }
    with store.connection.transaction(force_rollback=True):
        candidate = store.save_result(context, probe, lineage)
    try:
        with store.connection.transaction():
            store.read_result(context, candidate["handle"], 0, 1)
    except InsufficientPrivilege:
        return None
    return candidate


def source_metadata(source):
    return {
        k: v
        for k, v in asdict(source).items()
        if k not in ("table", "columns", "row_lineage")
    }


def execution_from_source(source):
    execution = {
        "table": deepcopy(source.table),
        "columns": deepcopy(source.columns),
        "row_lineage": deepcopy(source.row_lineage),
        "diagnostics": [],
        "coverage": [],
        "executor_version": "direct-projection/1",
        "durations_ms": {},
    }
    validate("schema/execution.schema.json", execution)
    ids = [row["row_id"] for row in execution["table"]]
    names = [column["name"] for column in execution["columns"]]
    if len(ids) != len(set(ids)) or len(names) != len(set(names)):
        raise CalculationError(
            "DUPLICATE_KEYS", "Row and column identities must be unique."
        )
    for row in execution["table"]:
        if set(row["values"]) != set(names) or not set(row["cells"]) <= set(names):
            raise CalculationError(
                "INVALID_ARGUMENT", "Rows must match their declared columns."
            )
    if set(execution["row_lineage"]) != {r["row_id"] for r in execution["table"]}:
        raise CalculationError(
            "INVALID_ARGUMENT", "Every output row must have explicit lineage."
        )
    return execution
