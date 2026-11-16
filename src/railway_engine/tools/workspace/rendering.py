"""Read-side W to VW adapter, over the same immutable stored handles."""

from copy import deepcopy

from psycopg.errors import InsufficientPrivilege

from railway_engine.calculations import CalculationError
from railway_engine.widgets.presets import choose_view, materialize_snapshot
from railway_engine.widgets.versions.storage import (
    execution_from_source,
    load_source,
    read_complete,
)


def resolve_auto(versions, arguments, context):
    """Resolve a server default from the immutable input, never model-written IR."""
    args = deepcopy(arguments)
    if args["preset"] == "auto":
        try:
            resolved = load_source(versions.store, context, args["handle"], "source")
        except InsufficientPrivilege as exc:
            raise CalculationError(
                "SCOPE_MISMATCH", "Workspace, conversation or handle scope refused."
            ) from exc
        args["preset"] = choose_view(
            execution_from_source(resolved.source), resolved.source
        )
    return args


def materialize(versions, full, context):
    if not full["ok"]:
        return full
    resolved = load_source(versions.store, context, full["handle"], "source")
    spec = deepcopy(full["spec"])
    # W's bounded role projection leaves the subject label empty for nonnumeric
    # sources. Fill VW's established slot only in the presentation copy.
    if (
        spec["view"]["preset"] == "source_comparison"
        and spec["view"]["slots"]["label"] is None
        and "subject" in {c["name"] for c in full["execution"]["columns"]}
    ):
        spec["view"]["slots"]["label"] = "subject"
    metadata = {}
    # Read established metadata from the pinned source handles, not latest rows.
    # Missing coverage/uncertainty is refused by VW rather than invented here.
    for source in full["spec"]["sources"]:
        raw = read_complete(versions.store, context, source["handle"])
        for row_id, columns in raw["render_tables"].get("cell_metadata", {}).items():
            metadata.setdefault(row_id, {}).update(deepcopy(columns))
    periods = {
        row["values"].get(resolved.source.period_field)
        for row in full["execution"]["table"]
    } - {None}
    # A single explicit key number has no span to summarize. VW's optional
    # executor must not ask V for an undefined same-period change.
    executor = versions.executor if len(periods) >= 2 else None
    packet = materialize_snapshot(
        spec,
        full["execution"],
        resolved.source,
        executor=executor,
        citations=resolved.citations,
        cell_metadata=metadata,
    )
    from railway_engine.widgets.versions.eligibility import interaction
    return full | {"presentation": packet, "interaction": interaction(versions, full, context, packet)}
