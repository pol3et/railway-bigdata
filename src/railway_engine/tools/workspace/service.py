"""Host boundary for the four cut tools; W remains the mutation authority."""

import json
from copy import deepcopy
from pathlib import Path

from jsonschema import ValidationError

from railway_engine.calculations import CalculationError
from railway_engine.calculations.contracts import validator
from railway_engine.widgets.versions.errors import control_result

from .rendering import materialize, resolve_auto

TOOLS = ("render_widget", "step_rescale", "step_append", "widget_annotate", "widget_reconfigure")
_DESCRIPTIONS = (
    "Draft one widget from a stored, scoped handle using a listed preset. Adding it to an existing saved report returns APPROVAL_REQUIRED; a person must accept the preview in the UI. No implicit row selection or fetching.",
    "Propose indexing a saved widget to an explicit base period. Returns APPROVAL_REQUIRED; a person must accept the preview in the UI. No version is committed by this tool.",
    "Propose appending a compatible stored result. Returns APPROVAL_REQUIRED; a person must accept the preview in the UI. No version is committed by this tool.",
    "Propose a note, reference line or status callout. Returns APPROVAL_REQUIRED; a person must accept the preview in the UI. No version is committed by this tool.",
    "Propose chart type, countries or period changes using checked native observations. Returns APPROVAL_REQUIRED; only a person can accept the before/after preview. No version is committed by this tool.",
)
_ROOT = Path(__file__).resolve().parents[4] / "contracts"


def check_preset(source_result, preset):
    """Enforce the checked view surface from source structure alone."""
    if source_result["render_tables"].get("project_detail") or source_result["kind"] == "passage_window":
        allowed = ("table",)
    elif source_result["kind"] == "stats_query" or (
        source_result['kind'] == 'analysis'
        and isinstance(source_result['render_tables'].get('pipeline_sha256'), str)
        and len(source_result['render_tables']['pipeline_sha256']) == 64
        and all(c in '0123456789abcdef' for c in source_result['render_tables']['pipeline_sha256'])
    ):
        allowed = ("line", "key_number", "bar", "table")
    else:
        allowed = ("line", "key_number")
    if preset not in allowed:
        raise CalculationError("UNSUPPORTED_FEATURE", "Use the checked preset for this source.")


def _validate(name, value):
    try:
        validator(name).validate(value)
    except ValidationError as exc:
        raise CalculationError(
            "INVALID_ARGUMENT",
            "Input does not match the frozen contract.",
            field=".".join(map(str, exc.absolute_path)) or None,
        ) from exc


def _chat_context(context):
    _validate("schema/request-context.schema.json", context)
    if (
        context["origin"] != "chat"
        or not context["user_id"]
        or not context["conversation_id"]
        or not context["agent_run_id"]
        or not context["tool_call_id"]
        or not context["task_id"]
        or context["turn_id"] != context["task_id"]
    ):
        raise CalculationError(
            "INVALID_ARGUMENT",
            "Model tools require host chat attribution and matching task/turn IDs.",
        )
    return deepcopy(context)


def compact(tool, full, context):
    """Canonical summary only: no rows, source text, spec or execution in a prompt."""
    if not full["ok"]:
        return full
    spec, execution = full["spec"], full["execution"]
    rows = execution["table"]
    field = spec["view"]["slots"]["series"]
    labels = sorted(
        {
            str(r["values"][field])
            for r in rows
            if field and r["values"].get(field) is not None
        }
    )
    diagnostics = deepcopy(execution["diagnostics"])
    data = {
        "widget_id": spec["id"],
        "version": full["version"]["version"],
        "preset": spec["view"]["preset"],
        "state": "ready" if rows else "empty",
        "series": list(dict.fromkeys(label[:120] for label in labels if label))[:256],
        "row_count": len(rows),
        "warnings": [],
        "diagnostics": diagnostics[:100],
    }
    # Projection limits never alter saved data. Bounded diagnostics remain valid
    # C objects, with their total affected_count retained even when IDs are cut.
    for item in data["diagnostics"]:
        item["row_ids"] = item["row_ids"][:8]
    result = {
        "schema_version": 1,
        "ok": True,
        "kind": tool,
        "handle": full["handle"],
        "handle_kind": "widget",
        "as_of_resolved": context["source_asof"],
        "row_count": len(rows),
        "matched_count": len(rows),
        "complete": True,
        "next_cursor": None,
        "preview_count": 0,
        "preview_truncated": False,
        "limitations": [],
        "data": data,
    }
    if (
        len(labels) > len(data["series"])
        or any(len(s) > 120 for s in labels)
        or len(diagnostics) > 100
        or any(len(item["row_ids"]) > 8 for item in execution["diagnostics"])
    ):
        result["limitations"].append(
            "Compact labels or diagnostics are abbreviated; the saved widget retains the full result."
        )
    # UTF-8 byte count is a conservative bound for byte-based tokenizers, even
    # for non-ASCII labels. Identity/counts are never dropped to meet the bound.
    while len(json.dumps(result, ensure_ascii=False).encode()) > 2000:
        if not result["limitations"]:
            result["limitations"].append(
                "Compact labels or diagnostics are abbreviated; the saved widget retains the full result."
            )
        if data["diagnostics"]:
            data["diagnostics"].pop()
        elif data["series"]:
            data["series"].pop()
        else:
            raise ValueError("Widget identity exceeds compact projection bounds")
    _validate("schema/result.schema.json", result)
    return result


class WorkspaceTools:
    """Trusted callers supply context separately; arguments are always model-only.

    No retries, source access, arbitrary patches, SQL or model calls are added.
    W owns transactions and idempotency; enclosing callers commit before emission.
    """

    def __init__(self, versions, *, expires_at=None, manifest_handle=None):
        self.versions = versions
        self.expires_at = expires_at
        self.manifest_handle = manifest_handle

    def tools(self):
        return [
            {
                "name": name,
                "description": description,
                "inputSchema": json.loads(
                    (_ROOT / "tools" / f"{name}.model.schema.json").read_text()
                ),
                "annotations": {
                    "readOnlyHint": False,
                    "destructiveHint": False,
                    "idempotentHint": True,
                    "openWorldHint": False,
                },
            }
            for name, description in zip(TOOLS, _DESCRIPTIONS)
        ]

    def call(self, name, arguments, context):
        try:
            if name not in TOOLS:
                raise CalculationError(
                    "UNSUPPORTED_FEATURE",
                    "Only the admitted workspace tools are available.",
                    allowed_values=TOOLS,
                )
            _validate(f"tools/{name}.model.schema.json", arguments)
            ctx = _chat_context(context)
            # Projection is part of the same atomic publication. A malformed
            # summary cannot leave behind a committed but unreported version.
            with self.versions.connection.transaction():
                source_result = None
                self.versions.manifest = None
                if self.expires_at is not None:
                    from railway_engine.tools.evidence.snapshot import guard, load, require_result
                    from railway_engine.widgets.versions.storage import read_complete
                    from railway_engine.runtime.routing.checks import derived_title
                    if not self.manifest_handle:
                        raise CalculationError("SCOPE_MISMATCH", "Trusted task manifest metadata is required.")
                    guard(self.versions.connection, ctx, self.expires_at)
                    manifest = load(self.versions.connection, ctx, self.manifest_handle)
                    self.versions.manifest = manifest
                    if name == "render_widget":
                        source_result = read_complete(self.versions.store, ctx, arguments["handle"])
                        require_result(manifest, source_result, ctx, arguments["handle"])
                        project_source = source_result['render_tables'].get('project_detail')
                        passage = source_result['kind'] == 'passage_window'
                        check_preset(source_result, arguments['preset'])
                        if arguments["preset"] == "key_number":
                            from railway_engine.calculations.core import Source, lookup
                            extra = source_result["render_tables"]
                            metadata = dict(extra["source_metadata"])
                            metadata.update(series_key=tuple(metadata["series_key"]), row_key=tuple(metadata["row_key"]))
                            if source_result["kind"] != "stats_query" or len(source_result["data"]) != 1:
                                raise CalculationError("INVALID_ARGUMENT", "Key-number requires exactly one native row.")
                            selected = source_result["data"][0]
                            row = lookup(Source(source_result["data"], source_result["columns"], extra["row_lineage"], **metadata),
                                         geo=selected["values"]["geo"], period=selected["values"]["period"])
                            if "partial" in row["cells"]["value"]["cell_flags"]:
                                raise CalculationError("INVALID_ARGUMENT", "Partial value cannot support a complete-period number.")
                        from .project_checks import TITLE
                        if passage:
                            from .document_checks import derived_title as passage_title
                            title = passage_title(source_result)
                        else:
                            title = TITLE if project_source else derived_title(source_result)
                        if arguments["title"] not in (None, title):
                            raise CalculationError("INVALID_ARGUMENT", "Model-written titles are unavailable; use null.")
                        arguments = arguments | {"title": title}
                    else:
                        pinned = manifest.get("widget_ref")
                        if not pinned or arguments["widget_id"] != pinned["widget_id"]:
                            raise CalculationError("SCOPE_MISMATCH", "Edits must target the selected widget.")
                        if name == "step_append":
                            source = read_complete(self.versions.store, ctx, arguments["handle"])
                            require_result(manifest, source, ctx, arguments["handle"])
                            if source["render_tables"].get("manifest_handle") != self.manifest_handle:
                                raise CalculationError("SCOPE_MISMATCH", "Append requires evidence from this task.")
                args = (
                    resolve_auto(self.versions, arguments, ctx)
                    if name == "render_widget"
                    else deepcopy(arguments)
                )
                full = self.versions.call(name, args, ctx)
                full = materialize(self.versions, full, ctx)
                if source_result is not None:
                    from railway_engine.runtime.routing.checks import check_widget
                    if source_result['kind'] == 'passage_window':
                        from .document_checks import check_passage_widget
                        check_passage_widget(full,source_result)
                    elif source_result['render_tables'].get('project_detail'):
                        from .project_checks import check_project_table
                        check_project_table(full,source_result)
                    else:
                        check_widget(full, source_result, self.versions, ctx)
                if self.expires_at is not None:
                    guard(self.versions.connection, ctx, self.expires_at)
                if name == 'render_widget':
                    from railway_engine.approvals import propose_addition
                    pending = propose_addition(self.versions, ctx, full)
                    if pending is not None:
                        return pending
                return compact(name, full, ctx)
        except CalculationError as exc:
            return exc.as_dict()

    def _full(self, context, action):
        try:
            with self.versions.connection.transaction():
                return materialize(self.versions, action(), context)
        except CalculationError as exc:
            return exc.as_dict()

    def control(self, context, widget_id, *, kind, preset, base_period):
        """User-only view/base operation, deliberately absent from MCP discovery."""
        ctx = deepcopy(context)
        result = self._full(
            ctx,
            lambda: self.versions.control(
                ctx,
                widget_id,
                kind=kind,
                preset=preset,
                base_period=base_period,
            ),
        )
        return control_result(result, kind)

    def undo(self, context, widget_id, scope="turn"):
        """User-only turn/call undo; never dispatchable through tools/call."""
        ctx = deepcopy(context)
        return self._full(ctx, lambda: self.versions.undo(ctx, widget_id, scope=scope))

    def read(self, context, widget_id, version=None):
        """Host-only coherent W snapshot plus VW presentation; absent from prompts."""
        ctx = deepcopy(context)
        return self._full(ctx, lambda: self.versions.read(ctx, widget_id, version))
