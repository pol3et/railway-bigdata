"""Atomic widget calls, replayable versions and explanations over merged S/V."""

from copy import deepcopy
from datetime import datetime
from uuid import NAMESPACE_URL, uuid5

import psycopg

from railway_engine.calculations import CalculationError, Executor, result_hashes
from railway_engine.db.serving import ServingStore

from . import edits
from .errors import control_result
from .patches import apply_patches, diff, digest, item_changes, spec_hash, validate
from .projection import project
from .storage import (
    find_render,
    load_source,
    project_lineage,
    read_complete,
    source_metadata,
    utc,
)

TOOLS = ("render_widget", "step_rescale", "step_append", "widget_annotate", "widget_reconfigure")


class WidgetVersions:
    """One connection with S's step-runner and widget-writer privileges.

    Each mutation uses a transaction/savepoint. The caller owns any surrounding
    transaction and must commit before transmitting events. No source network I/O.
    """

    def __init__(self, connection):
        self.connection = connection
        self.store = ServingStore(connection)
        self.executor = Executor(connection)
        self.manifest = None

    def _safe(self, action):
        try:
            with self.connection.transaction():
                return action()
        except CalculationError as exc:
            return exc.as_dict()
        except psycopg.errors.InsufficientPrivilege:
            return CalculationError(
                "SCOPE_MISMATCH", "Workspace, conversation or handle scope refused."
            ).as_dict()
        except psycopg.errors.SerializationFailure:
            return CalculationError(
                "STALE_VERSION", "The widget changed; re-read its head and retry."
            ).as_dict()
        except psycopg.errors.InvalidParameterValue:
            return CalculationError(
                "INVALID_ARGUMENT",
                "Stored request identity or writer arguments differ.",
            ).as_dict()

    def _context(self, context, *, mutation=False, mode=None):
        validate("schema/request-context.schema.json", context)
        if not context["user_id"] or not context["conversation_id"]:
            raise CalculationError(
                "INVALID_ARGUMENT", "A user and conversation are required."
            )
        if mutation and (not context["source_asof"] or not context["system_asof"]):
            raise CalculationError(
                "INVALID_ARGUMENT", "The host must freeze both task clocks."
            )
        if mode == "chat":
            if (
                context["origin"] != "chat"
                or not context["agent_run_id"]
                or not context["tool_call_id"]
                or not context["task_id"]
                or context["turn_id"] != context["task_id"]
            ):
                raise CalculationError(
                    "INVALID_ARGUMENT",
                    "Chat edits require a call and the same task/turn identity.",
                )
        elif mode in ("control", "undo"):
            if context["origin"] != mode or any(
                context[k] is not None
                for k in ("turn_id", "task_id", "tool_call_id", "agent_run_id")
            ):
                raise CalculationError(
                    "INVALID_ARGUMENT", "Direct actions have no chat run, call or turn."
                )
        elif mode == "render":
            if context["origin"] == "chat":
                self._context(context, mutation=True, mode="chat")
            elif context["origin"] != "template" or any(
                context[k] is not None
                for k in ("turn_id", "task_id", "tool_call_id", "agent_run_id")
            ):
                raise CalculationError(
                    "INVALID_ARGUMENT",
                    "Creation requires a chat call or a direct template action.",
                )
        return deepcopy(context)

    def _lock(self, context, key):
        # Transaction lock is also used on creation, before a widget ID exists.
        identity = digest([context["workspace_id"], context["conversation_id"], key])
        self.connection.execute(
            "SELECT pg_advisory_xact_lock(%s)", (int(identity[:16], 16) - (1 << 63),)
        )

    def _edit_id(self, context):
        return str(
            uuid5(
                NAMESPACE_URL,
                "railway-widget:"
                + digest(
                    [
                        context["workspace_id"],
                        context["conversation_id"],
                        context["idempotency_key"],
                    ]
                ),
            )
        )

    def _request(self, tool, args, context):
        return {"tool": tool, "arguments": deepcopy(args), "context": deepcopy(context)}

    def call(self, tool, arguments, context):
        def action():
            if tool not in TOOLS:
                raise CalculationError(
                    "UNSUPPORTED_FEATURE",
                    "This widget tool is deferred.",
                    allowed_values=TOOLS,
                )
            validate(
                "tools/" + tool + ".host.schema.json",
                {"arguments": arguments, "context": context},
            )
            ctx = self._context(
                context,
                mutation=True,
                mode="render" if tool == "render_widget" else "chat",
            )
            request = self._request(tool, arguments, ctx)
            if tool == "render_widget":
                return self._create(arguments, ctx, request)
            return self._edit(tool, arguments, ctx, request)

        return self._safe(action)

    def control(self, context, widget_id, *, kind, preset, base_period):
        def action():
            args = {
                "widget_id": widget_id,
                "kind": kind,
                "preset": preset,
                "base_period": base_period,
            }
            validate(
                "schema/widget.schema.json#/$defs/ControlEdit",
                dict(args, context=context),
            )
            ctx = self._context(context, mutation=True, mode="control")
            return self._edit("control", args, ctx, self._request("control", args, ctx))

        return control_result(self._safe(action), kind)

    def undo(self, context, widget_id, scope="turn"):
        def action():
            validate(
                "schema/widget.schema.json#/$defs/Undo",
                {"widget_id": widget_id, "scope": scope, "context": context},
            )
            ctx = self._context(context, mutation=True, mode="undo")
            args = {"widget_id": widget_id, "scope": scope}
            return self._edit("undo", args, ctx, self._request("undo", args, ctx))

        return self._safe(action)

    def _history(self, ctx, wid):
        head = self.store.read_widget(ctx, wid)
        history = [
            self.store.read_widget(ctx, wid, n) for n in range(1, head["version"])
        ] + [head]
        tasks = self.store._call('serve.approval_widget_tasks', ctx, wid)
        for row in history:
            row['approval_task_id'] = tasks.get(str(row['version']))
        return history

    def _retry(self, ctx, history, request):
        for saved in reversed(history):
            if saved["edit_id"] == self._edit_id(ctx) or (
                ctx["tool_call_id"] is not None
                and saved["call_id"] == ctx["tool_call_id"]
            ):
                result = read_complete(
                    self.store, ctx, saved["spec"]["provenance"]["lineage_root"]
                )
                if result["normalised_args"] != request:
                    raise CalculationError(
                        "INVALID_ARGUMENT",
                        "Idempotency identity was reused for a different request.",
                    )
                return self._response(ctx, saved, result, history)
        return None

    def _resolved(self, ctx, spec):
        resolved = {}
        for descriptor in spec["sources"]:
            source = load_source(
                self.store, ctx, descriptor["handle"], descriptor["id"]
            )
            if source.descriptor["snapshot_hash"] != descriptor["snapshot_hash"]:
                raise CalculationError(
                    "INVALID_ARGUMENT", "An immutable source snapshot changed."
                )
            resolved[descriptor["id"]] = source
        return resolved

    def _create(self, args, ctx, request):
        if ctx["base_version"] not in (None, 0):
            raise CalculationError("INVALID_ARGUMENT", "Creation has no base version.")
        self._lock(ctx, "create:" + ctx["idempotency_key"])
        source = load_source(self.store, ctx, args["handle"], "source")
        resolved = {"source": source}
        spec = {
            "schema_version": 2,
            "id": None,
            "version": 1,
            "parent_version": None,
            "title": args["title"] or "Widget",
            "sources": [source.descriptor],
            "steps": [],
            "params": [],
            "controls": [],
            "annotations": [],
            "interactions": [],
            "layout_hints": {
                "min_cols": 2,
                "min_rows": 2,
                "pref_cols": 6,
                "pref_rows": 4,
                "aspect": None,
                "compact_preset": None,
                "compact_below_cols": None,
            },
        }
        execution = edits.execute(self.executor, spec, resolved)
        spec["view"] = project(args["preset"], execution, source.source)
        probe = self._result_payload(ctx, request, execution, resolved, None)
        existing = self._find_render(ctx, probe, project_lineage(execution))
        if existing:
            stored = read_complete(self.store, ctx, existing["handle"])
            saved = self.store.read_widget(ctx, stored["render_tables"]["widget_id"], 1)
            return self._response(ctx, saved, stored, [saved])
        spec["id"] = str(self.store.create_widget(ctx, spec["title"]))
        return self._commit(
            ctx,
            request,
            spec,
            execution,
            resolved,
            None,
            [],
            "Create " + spec["view"]["preset"],
            [],
            [],
        )

    def _edit(self, tool, args, ctx, request, *, approval_preview=None, approval_context=None, preview_scope=True):
        wid = args["widget_id"]
        self._lock(ctx, "widget:" + wid)
        history = self._history(ctx, wid)
        retry = self._retry(ctx, history, request)
        if retry:
            return retry
        head = history[-1]
        if ctx["base_version"] != head["version"]:
            raise CalculationError(
                "STALE_VERSION",
                f"This widget is now at version {head['version']}. Re-read it and retry.",
            )
        previous = read_complete(
            self.store, ctx, head["spec"]["provenance"]["lineage_root"]
        )
        before = deepcopy(head["spec"])
        spec = deepcopy(before)
        resolved = self._resolved(ctx, spec)
        reverts = []
        ident = "s" + self._edit_id(ctx).replace("-", "")
        if tool in ("step_rescale", "step_append"):
            if tool == "step_append":
                resolved[ident + "-source"] = load_source(
                    self.store, ctx, args["handle"], ident + "-source"
                )
            summary = edits.add_step(
                self.executor, spec, args, tool, ident, resolved, "agent"
            )
        elif tool == "widget_annotate":
            summary = edits.annotate(
                spec, args, ident, previous["render_tables"]["execution"], "agent"
            )
        elif tool == "widget_reconfigure":
            from .reconfigure import apply
            summary, replacement = apply(self, ctx, spec, args, previous["render_tables"]["execution"], approval_context)
            if replacement is not None:
                resolved = replacement
        elif tool == "control":
            summary = edits.control(spec, args)
        else:
            targets = self._undo_targets(history, args["scope"])
            for target in reversed(targets):
                spec = apply_patches(spec, target["inverse_operations"])
            reverts = [v["widget_version_id"] for v in targets]
            summary = "undo: " + " · ".join(v["summary"] for v in targets)
            resolved = self._resolved(ctx, spec)
        try:
            execution = edits.execute(self.executor, spec, resolved)
        except CalculationError as exc:
            if exc.code in ("BASE_MISSING", "BASE_ZERO"):
                step = next((s for s in reversed(spec['steps']) if s['op'] == 'rescale'), None)
                if step:
                    raise edits.base_refusal(self.executor, spec, resolved, args, step['id'], exc) from exc
            raise
        if tool not in ("undo", "widget_undo"):
            edits.update_projection(
                spec,
                execution,
                resolved,
                dict(before, execution_columns=previous["columns"]),
            )
        else:
            # Validate restored view against output without rewriting the inverse.
            project(
                spec["view"]["preset"],
                execution,
                resolved["source"].source,
                spec["view"]["slots"]["y"],
            )
        if tool == 'widget_reconfigure':
            # Check the very same renderer used after acceptance before creating
            # a proposal; an incompatible chart must never be offered to a user.
            from railway_engine.widgets.presets import compile_view
            compile_view(spec['view']['preset'], execution, resolved['source'].source,
                         widget_id=wid, version=before['version'], slots=spec['view']['slots'],
                         annotations=spec['annotations'], citations=resolved['source'].citations)
        operations = diff(before, spec)
        coupled = [
            p
            for p in operations
            if p["path"].split("/")[1] in ("view", "params", "controls", "annotations")
        ]
        if tool == "widget_annotate":
            coupled = []
        from railway_engine.approvals import preview_change, propose
        preview = preview_change(before, spec, execution, summary, previous['render_tables']['execution'],
                                 self.manifest['manifest_handle'] if self.manifest else None, include_scope=preview_scope)
        if ctx['origin'] == 'chat':
            return propose(self, ctx, request, preview)
        if approval_preview is not None and preview['sha256'] != approval_preview:
            raise CalculationError('STALE_VERSION', 'The computed change differs from the accepted preview. Propose it again.')
        return self._commit(
            ctx,
            request,
            spec,
            execution,
            resolved,
            before,
            history,
            summary,
            reverts,
            coupled,
            operations,
            approval_context=approval_context,
        )

    def _undo_targets(self, history, scope):
        head = history[-1]
        if head["version"] == 1 or head["origin"] == "undo":
            raise CalculationError(
                "UNSUPPORTED_FEATURE",
                "There is no enabled edit to undo; redo is deferred.",
            )
        if scope == "call":
            return [head]
        task = lambda v: v.get('approval_task_id') or v['turn_id']
        latest = next((v for v in reversed(history) if task(v) is not None), None)
        if latest is None:
            raise CalculationError(
                "ITEM_NOT_FOUND", "There is no chat turn to undo; use call undo."
            )
        targets = [v for v in history if task(v) == task(latest)]
        if targets[0]["version"] == 1:
            raise CalculationError(
                "UNSUPPORTED_FEATURE", "Undoing widget creation is deferred."
            )
        intervening = [
            v
            for v in history
            if targets[0]["version"] <= v["version"] <= head["version"]
            and v not in targets
        ]
        if intervening:
            raise CalculationError(
                "DEPENDENT_ITEMS",
                "Intervening changes: " + "; ".join(f"v{v['version']} {v['summary']}" for v in intervening) + ". Keep current or undo the last call.",
            )
        return targets

    def _result_payload(self, ctx, request, execution, resolved, wid, *, approval_context=None):
        citations, values = {}, {}
        manifests = set()
        manifest_handles = set()
        active_manifest = self.manifest if ctx.get("origin") == "chat" or approval_context else None
        for item in resolved.values():
            stored = read_complete(self.store, ctx, item.descriptor["handle"])
            manifests.add(stored.get("evidence_manifest_sha"))
            manifest_handles.add(stored["render_tables"].get("manifest_handle"))
            if active_manifest is not None:
                from railway_engine.tools.evidence.snapshot import require_result
                require_result(active_manifest, stored, approval_context or ctx, item.descriptor["handle"])
            citations.update(item.citations)
            values.update(item.record_values)
        if active_manifest is None and len(manifests) > 1:
            raise CalculationError("SCOPE_MISMATCH", "Mixed evidence manifests require an explicitly frozen prior-result selection.")
        sha = active_manifest["evidence_manifest_sha"] if active_manifest is not None else next(iter(manifests), None)
        meta = source_metadata(resolved["source"].source)
        # Commit replaces value_field with the explicitly displayed measure so
        # rendering this execution handle preserves the user's indexed view.
        payload = {
            "kind": "widget_execution",
            "normalised_args": request,
            "source_time_basis": "captured",
            "engine_version": execution["executor_version"],
            "columns": execution["columns"],
            "status": "success",
            "output": execution["table"],
            "row_count": len(execution["table"]),
            "coverage": {"scopes": execution["coverage"]},
            "warnings": execution["diagnostics"],
            "catalog_refs": [],
            "render_tables": {
                "widget_id": wid,
                "execution": execution,
                "source_metadata": meta,
                "row_lineage": execution["row_lineage"],
                "citations": [citations[k] for k in sorted(citations)],
                "record_values": values,
            },
        }
        if sha is not None:
            payload["evidence_manifest_sha"] = sha
            payload["render_tables"]["evidence_manifest_sha"] = sha
            payload["render_tables"]["task_id"] = ctx.get("task_id")
            payload["render_tables"]["manifest_handle"] = (active_manifest["manifest_handle"]
                if active_manifest is not None else next(iter(manifest_handles)) if len(manifest_handles) == 1 else None)
        return payload

    def _find_render(self, ctx, payload, lineage):
        # The legacy retry helper deliberately projects a minimal envelope. New
        # manifested results must retain the fence even in a rolled-back probe.
        if "evidence_manifest_sha" not in payload:
            return find_render(self.store, ctx, payload, lineage)
        probe = {k: payload[k] for k in ("kind", "normalised_args", "source_time_basis",
            "engine_version", "status", "row_count", "output", "evidence_manifest_sha")}
        with self.connection.transaction(force_rollback=True):
            candidate = self.store.save_result(ctx, probe, lineage)
        try:
            with self.connection.transaction():
                self.store.read_result(ctx, candidate["handle"], 0, 1)
        except psycopg.errors.InsufficientPrivilege:
            return None
        return candidate

    def _commit(
        self,
        ctx,
        request,
        spec,
        execution,
        resolved,
        before,
        history,
        summary,
        reverts,
        coupled,
        operations=None,
        approval_context=None,
    ):
        base = history[-1]["version"] if history else 0
        spec.update(version=base + 1, parent_version=base or None)
        data_hash = result_hashes(execution)["value_hash"]
        metadata_hash = digest(
            {
                "columns": execution["columns"],
                "coverage": execution["coverage"],
                "lineage": execution["row_lineage"],
            }
        )
        payload = self._result_payload(ctx, request, execution, resolved, spec["id"], approval_context=approval_context)
        payload["render_tables"]["source_metadata"]["value_field"] = (
            spec["view"]["slots"]["y"] or ""
        )
        result_context = ctx
        if ctx["origin"] in ("control", "undo") and history:
            source_handle = (self.manifest['manifest_handle'] if approval_context and self.manifest
                             else history[-1]["spec"]["provenance"]["lineage_root"])
            source = read_complete(self.store, ctx, source_handle)
            if source.get("evidence_manifest_sha") is not None:
                # TC authorizes a direct derivation through its exact source
                # result, with the same evidence digest and informational clocks.
                payload["refreshed_from_id"] = source["id"]
                payload["evidence_manifest_sha"] = source["evidence_manifest_sha"]
                payload["render_tables"].update(evidence_manifest_sha=source["evidence_manifest_sha"],
                    manifest_handle=self.manifest['manifest_handle'] if approval_context and self.manifest
                        else source["render_tables"]["manifest_handle"])
                result_context = ctx | {k: utc(source[k]) for k in ("source_asof", "system_asof")}
        saved = self.store.save_result(
            result_context, payload, project_lineage(execution, [s["id"] for s in spec["steps"]])
        )
        spec["provenance"] = {
            "run_id": ctx["agent_run_id"],
            "spec_hash": spec_hash(spec),
            "data_hash": data_hash,
            "metadata_hash": metadata_hash,
            "executor": execution["executor_version"],
            "computed_at": utc(
                self.connection.execute("SELECT clock_timestamp()").fetchone()[0]
            ),
            "source_handles": [s["handle"] for s in spec["sources"]],
            "lineage_root": saved["handle"],
            "coverage": execution["coverage"],
            "warnings": execution["diagnostics"],
        }
        validate("schema/widget.schema.json", spec)
        ops = operations or []
        inverse = diff(spec, before) if before else []
        changes = item_changes(before, spec) if before else []
        summary = " ".join(summary.splitlines())[:80]
        row = self.store.append_widget_version(
            ctx,
            spec["id"],
            base,
            {
                "edit_id": self._edit_id(ctx),
                "actor": "agent" if ctx["origin"] == "chat" else "user",
                "summary": summary,
                "spec": spec,
                "schema_version": 2,
                "spec_hash": spec_hash(spec),
                "data_hash": data_hash,
                "metadata_hash": metadata_hash,
                "result_id": saved["id"],
                "operations": ops,
                "inverse_operations": inverse,
                "coupled_updates": coupled,
                "item_changes": changes,
                "reverts": reverts,
                "diagnostics": execution["diagnostics"],
            },
        )
        result = read_complete(self.store, ctx, saved["handle"])
        return self._response(ctx, row, result, history + [row])

    def _version_entry(self, row):
        keys = (
            "widget_version_id",
            "widget_id",
            "version",
            "parent_version",
            "parent_version_id",
            "edit_id",
            "turn_id",
            "call_id",
            "actor",
            "actor_id",
            "origin",
            "reverts",
            "summary",
            "operations",
            "inverse_operations",
            "coupled_updates",
            "item_changes",
            "spec_hash",
            "data_hash",
            "metadata_hash",
            "diagnostics",
        )
        entry = {k: row[k] for k in keys}
        entry.update(execution_id=row["result_id"], created_at=utc(row["created_at"]))
        validate("schema/widget.schema.json#/$defs/VersionEntry", entry)
        return entry

    def _events(self, row, history):
        data = {
            k: row[k]
            for k in (
                "widget_version_id",
                "widget_id",
                "version",
                "parent_version_id",
                "turn_id",
                "origin",
                "summary",
            )
        }
        data.update(actor_kind=row["actor"], created_at=utc(row["created_at"]))
        events = [
            {
                "id": "w:" + row["widget_id"] + ":" + str(row["version"]),
                "type": "widget.version_committed",
                "data": data,
            }
        ]
        if row["reverts"]:
            reverted = [v for v in history if v["widget_version_id"] in row["reverts"]]
            elapsed = (
                datetime.fromisoformat(row["created_at"])
                - max(datetime.fromisoformat(v["created_at"]) for v in reverted)
            ).total_seconds()
            events.append(
                {
                    "id": "wr:" + row["widget_version_id"],
                    "type": "widget.reverted",
                    "data": {
                        "widget_version_id": row["widget_version_id"],
                        "reverts": row["reverts"],
                        "reverted_actor_kinds": sorted({v["actor"] for v in reverted}),
                        "item_id": None,
                        "actor_kind": row["actor"],
                        "seconds_since_reverted_commit": max(0, elapsed),
                    },
                }
            )
        return events

    def _response(self, ctx, row, result, history):
        return {
            "ok": True,
            "version": self._version_entry(row),
            "spec": row["spec"],
            "execution": result["render_tables"]["execution"],
            "handle": result["handle"],
            "events": self._events(row, history),
        }

    def read(self, context, widget_id, version=None):
        def action():
            ctx = self._context(context)
            history = self._history(ctx, widget_id)
            row = (
                history[-1]
                if version is None
                else next((v for v in history if v["version"] == version), None)
            )
            if row is None:
                raise CalculationError("ITEM_NOT_FOUND", "No such widget version.")
            result = read_complete(
                self.store, ctx, row["spec"]["provenance"]["lineage_root"]
            )
            return self._response(ctx, row, result, history)

        return self._safe(action)

    def events(self, context, widget_id, after_version=0):
        def action():
            ctx = self._context(context)
            if type(after_version) is not int or after_version < 0:
                raise CalculationError(
                    "INVALID_ARGUMENT", "after_version must be a nonnegative integer."
                )
            history = self._history(ctx, widget_id)
            return [
                event
                for row in history
                if row["version"] > after_version
                for event in self._events(row, history)
            ]

        return self._safe(action)

    def explain(self, context, widget_id, version, row_id, column):
        def action():
            validate(
                "schema/widget.schema.json#/$defs/ExplainRequest",
                {
                    "widget_id": widget_id,
                    "version": version,
                    "row_id": row_id,
                    "column": column,
                    "context": context,
                },
            )
            ctx = self._context(context)
            saved = self.store.read_widget(ctx, widget_id, version)
            result = read_complete(
                self.store, ctx, saved["spec"]["provenance"]["lineage_root"]
            )
            extra = result["render_tables"]
            execution = extra["execution"]
            row = next((r for r in execution["table"] if r["row_id"] == row_id), None)
            if row is None:
                raise CalculationError(
                    "ITEM_NOT_FOUND", "No row with this ID.", field="row_id"
                )
            if column not in row["values"]:
                raise CalculationError(
                    "COLUMN_NOT_AT_POSITION",
                    "No such output column.",
                    field="column",
                    allowed_values=list(row["values"]),
                )
            inputs = execution["row_lineage"][row_id]
            citations = {c["evidence_id"]: c for c in extra["citations"]}
            evidence = set(row["evidence_ids"])
            for usage in inputs:
                evidence.update(
                    extra["record_values"]
                    .get(usage["record_id"], {})
                    .get("evidence_ids", [])
                )
            if not evidence <= citations.keys():
                raise CalculationError(
                    "DOCUMENT_NOT_STORED",
                    "Citation metadata is unavailable for this saved result.",
                )
            step = next(
                (s for s in reversed(saved["spec"]["steps"]) if s.get("as") == column),
                None,
            )
            derivation = None
            if step:
                derivation = {
                    "step_id": step["id"],
                    "op": "rescale.index_base",
                    "formula_text": step["scale"] + " × value / base",
                    "inputs": [
                        {
                            "record_id": i["record_id"],
                            "role": i["role"],
                            "value": extra["record_values"]
                            .get(i["record_id"], {})
                            .get("value"),
                            "status": extra["record_values"]
                            .get(i["record_id"], {})
                            .get("status"),
                        }
                        for i in inputs
                    ],
                    "population_note": None,
                }
            response = {
                "widget_id": widget_id,
                "version": version,
                "row_id": row_id,
                "column": column,
                "inputs": inputs,
                "citations": [citations[k] for k in sorted(evidence)],
                "derivation": derivation,
            }
            validate("schema/widget.schema.json#/$defs/ExplainResult", response)
            return response

        return self._safe(action)
