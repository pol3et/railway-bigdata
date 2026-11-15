"""Frozen statistical evidence and exact calculations behind the MCP boundary."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from jsonschema import ValidationError
from railway_engine.calculations import CalculationError, Executor, Source
from railway_engine.calculations.contracts import validator
from railway_engine.catalogue import Catalogue, CatalogueError
from railway_engine.catalogue.service import periods
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions.storage import load_source, project_lineage, read_complete, source_metadata
from .snapshot import guard, load

ROOT = Path(__file__).resolve().parents[4] / "contracts"
TOOLS = ("catalog_search", "stats_query", "record_get", "docs_search", "docs_read", "analyze")


def column(name, kind="string", **kw):
    return dict(name=name, data_type=kind, label=name, measure_kind=None, unit_code=None,
        unit_dimension=None, scale_to_base=None, additive_axes=[], time_rollup="none", geo_rollup="none",
        price_basis=None, currency=None, adjustment=None, flag_column=None, coverage_column=None,
        base_period=None, value_origin_column=None) | kw


def closed(value, schema):
    return {k: value[k] for k in schema["required"]}


class EvidenceTools:
    def __init__(self, connection, *, manifest_handle=None, expires_at=None):
        self.connection = connection
        self.store = ServingStore(connection)
        self.manifest_handle, self.expires_at = manifest_handle, expires_at

    def tools(self):
        return [dict(name=name, description="Read frozen evidence; unsupported branches refuse explicitly.",
            inputSchema=json.loads((ROOT / "tools" / f"{name}.model.schema.json").read_text()),
            annotations=dict(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)) for name in TOOLS]

    def result(self, context, handle):
        result = read_complete(self.store, context, handle)
        if result["render_tables"].get("manifest_handle") != self.manifest_handle:
            raise CalculationError("SCOPE_MISMATCH", "Handle is outside the frozen task.")
        return result

    def facts(self, context, handle):
        rows = self.result(context, handle)["data"]
        result = dict(handle=handle, rows=[dict(row_id=r["row_id"],
            keys={k: v for k, v in r.get("values", {}).items() if k != "value"}, role="value") for r in rows])
        if len(json.dumps(result).encode()) > 1_000_000:
            raise CalculationError("ROW_LIMIT_EXCEEDED", "Selected fact addresses exceed the bounded metadata.")
        return result

    def call(self, name, arguments, context):
        try:
            if name not in TOOLS or name in ("docs_search", "docs_read"):
                raise CalculationError("UNSUPPORTED_FEATURE", "This version serves published statistics only.")
            validator(f"tools/{name}.model.schema.json").validate(arguments)
            validator("schema/request-context.schema.json").validate(context)
            with self.connection.transaction():
                guard(self.connection, context, self.expires_at)
                manifest = load(self.connection, context, self.manifest_handle)
                result = getattr(self, "_" + name)(arguments, context, manifest)
                validator("schema/result.schema.json").validate(result)
                # Validate complete addressability before committing a result.
                self.facts(context, result["handle"])
                guard(self.connection, context, self.expires_at)
                return result
        except ValidationError as exc:
            return CalculationError("INVALID_ARGUMENT", "Input or result violates the frozen contract.", field=".".join(map(str, exc.absolute_path)) or None).as_dict()
        except CatalogueError as exc:
            code = "AMBIGUOUS_PRIMARY" if exc.code == "AMBIGUOUS_PRIMARY" else "UNSUPPORTED_FEATURE" if exc.code == "DEFERRED_FEATURE" else "INVALID_ARGUMENT"
            return CalculationError(code, "No accepted native binding matches this request.").as_dict()
        except CalculationError as exc:
            return exc.as_dict()

    def _save(self, name, args, ctx, rows, data, *, columns=(), extra=None, lineage=None, limitations=()):
        extra = (extra or {}) | {"manifest_handle": self.manifest_handle}
        stored_kind = {"catalog_search": "search_hits", "analyze": "analysis", "record_get": "record_detail"}.get(name, name)
        payload = dict(kind=stored_kind, normalised_args=args, source_time_basis="captured", engine_version="evidence/1",
            status="success", output=rows, row_count=len(rows), columns=list(columns), render_tables=extra,
            coverage=data.get("coverage", {}), warnings=[], catalog_refs=[])
        handle = self.store.save_result(ctx, payload, lineage or [])["handle"]
        count = len(data.get("rows", data.get("entries", [])))
        return dict(schema_version=1, ok=True, kind=name, handle=handle,
            handle_kind="derived" if name == "analyze" else "record_detail" if name == "record_get" else "table",
            as_of_resolved=ctx["source_asof"], row_count=len(rows), matched_count=len(rows), complete=True,
            next_cursor=None, preview_count=count, preview_truncated=count < len(rows), limitations=list(limitations), data=data)

    def _catalog_search(self, args, ctx, manifest):
        # Every returned hit has its identity visible; no hidden search page.
        if args["limit"] > 8:
            raise CalculationError("ROW_LIMIT_EXCEEDED", "Catalogue pages expose at most eight complete identities.")
        result = Catalogue(manifest["catalogue"]).search(**args)
        defs = json.loads((ROOT / "schema/result.schema.json").read_text())["$defs"]
        entries = []
        for entry in result["entries"]:
            if args["kind"] == "bindings":
                metric = Catalogue(manifest["catalogue"])._metric(entry["metric_id"])
                entry = dict(metric_id=entry["metric_id"], label=metric["label"], unit=entry["unit"], bindings=[entry])
            entries.append(dict(metric_id=entry["metric_id"], label=entry["label"], unit=entry["unit"],
                bindings=[closed(b, defs["Binding"]) for b in entry["bindings"]]))
        rows = [dict(row_id=e["metric_id"], values={"metric": e["metric_id"]}) for e in entries]
        saved = self._save("catalog_search", args, ctx, rows, dict(entries=entries,
            unavailable_reason=None if result["available"] else "Dimension tables are unavailable."), limitations=result["limitations"])
        saved.update(matched_count=result.get("matched_count", 0), next_cursor=result.get("next_cursor"), complete=result.get("next_cursor") is None)
        return saved

    def _stats_query(self, args, ctx, manifest):
        cat = Catalogue(manifest["catalogue"])
        chosen = cat.select_binding(args["metric_id"], args["geo"], args["frequency"], args["period_from"], args["period_to"],
            binding_id=args["binding_id"], rollup_to=args["rollup_to"], other_publishers=args["other_publishers"], as_of=args["as_of"])
        binding = cat._binding(chosen["binding_id"])
        for slot in (1, 2):
            dim = args[f"dim{slot}"]
            if dim and (dim not in binding["native_filter"] or args[f"values{slot}"] != [binding["native_filter"][dim]]):
                raise CalculationError("UNSUPPORTED_FEATURE", "Only accepted native filters are available.")
        if args["group_by"] not in ([], ["geo"]):
            raise CalculationError("UNSUPPORTED_FEATURE", "Only native country series are available.")
        if binding["conversion_scale"] != "1" or binding["conversion_offset"] != "0":
            raise CalculationError("UNSUPPORTED_FEATURE", "Binding needs a conversion executor not available in this version.")
        sem = cat.semantics[binding["semantics_id"]]
        columns = [column("geo"), column("period", "period"), column("value", "decimal", **{k: sem[k] for k in
            ("measure_kind", "unit_code", "unit_dimension", "scale_to_base", "additive_axes", "time_rollup", "geo_rollup")}, adjustment="raw")]
        obs = {(o["series_id"], o["period_key"]): o for o in manifest["observations"]}
        captures = {c["record_id"]: c for c in manifest["captures"]}
        rows, lineage, citations = [], {}, {}
        missing = {(m["geo"], m["period"]): m["missing_reason"] for m in chosen["coverage"]["missing"]}
        for geo in args["geo"]:
            series = [s for s in cat._series(binding) if s["dimensions"][binding["dimension_map"]["geo"]] == geo]
            for period in periods(args["frequency"], args["period_from"], args["period_to"]):
                o = obs.get((series[0]["id"], period)) if series else None
                rid = o["record_id"] if o else str(uuid5(NAMESPACE_URL, f"{self.manifest_handle}:{binding['id']}:{geo}:{period}"))
                cell = dict(value=o["value_num"] if o else None, value_status=o["value_status"] if o else None,
                    cell_flags=o["cell_flags"] if o else [], missing_reason=o["missing_reason"] if o else missing.get((geo, period), "not_observed"),
                    missing_detail=None, flags=o["flags"] if o else [])
                rows.append(dict(row_id=rid, values=dict(geo=geo, period=period, value=cell["value"]), cells={"value": cell}, evidence_ids=[o["evidence_id"]] if o else []))
                lineage[rid] = [dict(record_id=rid, role="value", step_id=None, decision_id=None)] if o else []
                if o:
                    c = captures[rid]
                    citations[c["evidence_id"]] = dict(evidence_id=c["evidence_id"], kind="table_cell", publisher=c["publisher"], title=c["title"],
                        edition=c["edition_id"], known_from=c["known_from"].replace("+00:00", "Z"), locator_summary=f"{geo} {period}", open_route="/api/evidence/" + c["evidence_id"])
        source = Source(rows, columns, lineage, ("geo",), ("geo", "period"), "period", "value", args["metric_id"], binding["comparability_class"], args["frequency"])
        extra = dict(source_metadata=source_metadata(source), row_lineage=lineage, citations=list(citations.values()),
            label=cat._metric(args["metric_id"])["label"], query_ref={"tool": "stats_query", "arguments": args},
            binding=chosen, captures=[captures[r["row_id"]] for r in rows if r["row_id"] in captures])
        coverage = {k: chosen["coverage"][k] for k in ("requested_geos", "period_from", "period_to", "cells_expected", "cells_observed")}
        coverage.update(missing=chosen["coverage"]["missing"][:8], partial_periods=[])
        data = {k: chosen[k] for k in ("metric_id", "binding_id", "binding_choice_reason", "publisher_id", "unit", "frequency", "rolled_up_from", "rollup_method", "population_note", "publishers_check")}
        data.update(columns=columns, coverage=coverage, rows=[dict(row_id=r["row_id"], values=r["values"],
            **{k:v for k,v in r["cells"]["value"].items() if k != "value"}, evidence_ids=r["evidence_ids"], corroboration=None) for r in rows[:8]])
        return self._save("stats_query", args, ctx, rows, data, columns=columns, extra=extra,
            lineage=project_lineage({"row_lineage": lineage}), limitations=chosen["limitations"])

    def _analyze(self, args, ctx, manifest):
        stored = self.result(ctx, args["handle"])
        if stored["kind"] != "stats_query":
            raise CalculationError("UNSUPPORTED_FEATURE", "Analyze needs a native statistics handle.")
        source = load_source(self.store, ctx, args["handle"], "s1").source
        result = Executor(self.connection).analyze(source, args)
        value_field = args["recipe"]
        rows = [{k:v for k,v in r.items() if k != "input_row_ids"} for r in result["rows"]]
        data = dict(recipe=result["recipe"], formula=result["formula"], rounding=result["rounding"],
            refused=[dict(series=r["series"].get("geo", str(r["series"])), reason=r["reason"]) for r in result["refused"]],
            rows=[dict(row_id=r["row_id"], geo=r["values"]["geo"], value=r["values"][value_field], input_row_ids=r["input_row_ids"], evidence_ids=r["evidence_ids"]) for r in result["rows"][:8]])
        extra = deepcopy(stored["render_tables"])
        extra.update(row_lineage=result["row_lineage"], calculation={"arguments": args, "formula": result["formula"], "refused": result["refused"]})
        derived_column = deepcopy(source.columns[-1]) | {"name": value_field, "label": value_field}
        if value_field == "percent_change":
            derived_column.update(unit_code="percent", unit_dimension="dimensionless", scale_to_base="0.01", measure_kind="rate", additive_axes=[], time_rollup="none")
        extra["source_metadata"]["value_field"] = value_field
        return self._save("analyze", args, ctx, rows, data, columns=source.columns + [derived_column], extra=extra,
            lineage=project_lineage({"row_lineage": result["row_lineage"]}))

    def _record_get(self, args, ctx, manifest):
        capture = next((c for c in manifest["captures"] if c["record_id"] == args["record_id"]), None)
        if capture is None:
            raise CalculationError("ITEM_NOT_FOUND", "Record is outside this frozen statistics manifest.")
        record = capture["record"]
        record = dict(record, known_from=record["known_from"].replace("+00:00", "Z"), recorded_at=record["recorded_at"].replace("+00:00", "Z"))
        detail = dict(record=record, statement_role="observation", retention=capture["retention"],
            payload=dict(table="stats.observation", record=record, row=capture["observation"]))
        return self._save("record_get", args, ctx, [dict(row_id=record["id"], values={}, detail=detail)],
            dict(record_id=record["id"], rows=[detail]))
