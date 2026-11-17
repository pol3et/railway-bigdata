"""Frozen statistical evidence and exact calculations behind the MCP boundary."""
from copy import deepcopy
from dataclasses import replace
import json
import re
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from jsonschema import ValidationError
from psycopg.types.json import Jsonb
from railway_engine.calculations import CalculationError, Executor, Source
from railway_engine.calculations.contracts import validator
from railway_engine.catalogue import Catalogue, CatalogueError
from railway_engine.catalogue.service import periods
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions.storage import load_source, project_lineage, read_complete, source_metadata
from .snapshot import guard, load, require_result

ROOT = Path(__file__).resolve().parents[4] / "contracts"
TOOLS = ("catalog_search", "catalogue_search", "catalogue_coverage", "stats_query", "record_get", "docs_search", "docs_read", "analyze")


def column(name, kind="string", **kw):
    return dict(name=name, data_type=kind, label=name, measure_kind=None, unit_code=None,
        unit_dimension=None, scale_to_base=None, additive_axes=[], time_rollup="none", geo_rollup="none",
        price_basis=None, currency=None, adjustment=None, flag_column=None, coverage_column=None,
        base_period=None, value_origin_column=None) | kw


def closed(value, schema):
    return {k: value[k] for k in schema["required"]}


def record_detail(row, evidence):
    """Project TC's typed frozen record into the existing closed writer envelope."""
    tables = {k: "entity." + k for k in ("entity", "entity_name", "entity_identifier", "organisation",
        "project", "place", "funding_programme", "funding_record", "contract", "party_role")}
    tables.update({k: "fact." + k for k in ("statement", "money_flow", "claim", "assertion")})
    tables["observation"] = "stats.observation"
    table = tables.get(row["kind"])
    if table is None or not isinstance(row.get("data"), dict):
        raise CalculationError("UNSUPPORTED_FEATURE", "This frozen record has no typed detail reader.")
    schema = json.loads((ROOT / "schema/writers.schema.json").read_text())["$defs"][table]
    record = closed(row, json.loads((ROOT / "schema/record.schema.json").read_text()))
    for key in ("known_from", "recorded_at"):
        record[key] = record[key].replace("+00:00", "Z")
    payload = closed(row["data"], schema)
    for key, value in payload.items():
        prop = json.dumps(schema["properties"][key])
        if value is not None and key.endswith("_period") and isinstance(value, str):
            match = re.fullmatch(r"\[(\d{4}-\d\d-\d\d),(\d{4}-\d\d-\d\d)\)", value)
            if not match:
                raise CalculationError("UNSUPPORTED_FEATURE", "The stored period cannot be represented by this detail contract.")
            payload[key] = dict(zip(("start", "end"), match.groups()))
        elif isinstance(value, (float, int)) and not isinstance(value, bool) and '"pattern"' in prop:
            if isinstance(value, float):
                raise CalculationError("UNSUPPORTED_FEATURE", "An exact decimal detail projection is required.")
            payload[key] = str(value)
    return dict(record=record, statement_role=payload.get("statement_role"), retention=evidence["retention"],
                payload=dict(table=table, record=record, row=payload))


class EvidenceTools:
    def __init__(self, connection, *, manifest_handle=None, expires_at=None, embedder=None, query_pool=None):
        self.connection = connection
        self.store = ServingStore(connection)
        self.manifest_handle, self.expires_at = manifest_handle, expires_at
        self.embedder = embedder
        from threading import Event
        self.query_pool,self.cancel=query_pool,Event()

    def tools(self):
        return [dict(name=name, description="Read frozen evidence; unsupported branches refuse explicitly.",
            inputSchema=json.loads((ROOT / "tools" / f"{name}.model.schema.json").read_text()),
            annotations=dict(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)) for name in TOOLS]

    def result(self, context, handle):
        result = read_complete(self.store, context, handle)
        require_result(load(self.connection, context, self.manifest_handle), result, context, handle)
        return result

    def facts(self, context, handle):
        stored = self.result(context, handle)
        if stored['kind'] == 'passage_window' or stored['data'] and 'passage_id' in stored['data'][0]:
            from .documents import facts
            return facts(stored)
        rows = stored['data']
        result = dict(handle=handle, rows=[dict(row_id=r.get("row_id",r.get("passage_id")),
            keys={k: v for k, v in r.get("values", {}).items() if k != "value"}, role="value") for r in rows])
        if len(json.dumps(result).encode()) > 1_000_000:
            raise CalculationError("ROW_LIMIT_EXCEEDED", "Selected fact addresses exceed the bounded metadata.")
        return result

    def call(self, name, arguments, context):
        try:
            if name not in TOOLS:
                raise CalculationError("UNSUPPORTED_FEATURE", "This version serves published statistics only.")
            if name in ('docs_search', 'docs_read'):
                from .documents import validate_arguments
                validate_arguments(name, arguments)
            validator(f"tools/{name}.model.schema.json").validate(arguments)
            validator("schema/request-context.schema.json").validate(context)
            if name=='docs_search' and self.query_pool is not None:
                from datetime import UTC,datetime
                import time
                from .embedding_worker import EncodedQuery
                with self.connection.transaction():
                    guard(self.connection,context,self.expires_at)
                    load(self.connection,context,self.manifest_handle)
                remaining=(datetime.fromisoformat(self.expires_at.replace('Z','+00:00'))-datetime.now(UTC)).total_seconds()
                vector=self.query_pool.query(arguments['query'],deadline=time.monotonic()+max(0,min(5,remaining-6)),cancel=self.cancel)
                self.embedder=EncodedQuery(arguments['query'],vector) if vector is not None else None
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
        manifest = load(self.connection, ctx, self.manifest_handle)
        sha = manifest["evidence_manifest_sha"]
        extra = (extra or {}) | {"manifest_handle": self.manifest_handle,
                                "evidence_manifest_sha": sha, "task_id": ctx["task_id"]}
        stored_kind = {"catalog_search": "search_hits", "catalogue_search": "search_hits", "catalogue_coverage": "search_hits", "docs_search": "search_hits", "analyze": "analysis", "record_get": "record_detail"}.get(name, name)
        payload = dict(kind=stored_kind, normalised_args=args, source_time_basis="captured", engine_version="evidence/1",
            status="success", output=rows, row_count=len(rows), columns=list(columns), render_tables=extra,
            coverage=data.get("coverage", {}), warnings=[], catalog_refs=[], evidence_manifest_sha=sha)
        handle = self.store.save_result(ctx, payload, lineage or [])["handle"]
        count = len(rows) if name in ('catalogue_search', 'catalogue_coverage') else len(data.get("rows", data.get("entries", [])))
        return dict(schema_version=1, ok=True, kind=name, handle=handle,
            handle_kind="derived" if name == "analyze" else "record_detail" if name == "record_get" else "table",
            as_of_resolved=ctx["source_asof"], row_count=len(rows), matched_count=len(rows), complete=True,
            next_cursor=None, preview_count=count, preview_truncated=count < len(rows), limitations=list(limitations), data=data)

    def _catalogue_search(self, args, ctx, manifest):
        from railway_engine.catalogue.lookup import CatalogueLookup
        lookup = CatalogueLookup(manifest['catalogue'], require_pinned=True)
        data = dict(results=[item | {'candidates': lookup.catalogue_search(**item)} for item in args['lookups']])
        rows = [dict(row_id=f'{i}:{c["id"]}', values={'id': c['id']})
            for i, result in enumerate(data['results']) for c in result['candidates']]
        return self._save('catalogue_search', args, ctx, rows, data)

    def _catalogue_coverage(self, args, ctx, manifest):
        from railway_engine.catalogue.lookup import CatalogueLookup
        data = CatalogueLookup(manifest['catalogue'], require_pinned=True).catalogue_coverage(**args)
        rows = [dict(row_id=f'{g["geo"]}:{c["period"]}', values=dict(geo=g['geo'], **c))
            for g in data['countries'] for c in g['cells']]
        return self._save('catalogue_coverage', args, ctx, rows, data)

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
        if manifest['representations'].get('project_roots'):
            raise CalculationError('UNSUPPORTED_FEATURE', 'Project amounts cannot be aggregated or relabelled.')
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
        extra.update(row_lineage=result["row_lineage"], calculation={"arguments": args, "formula": result["formula"],
                     "refused": result["refused"], "diagnostics": result["diagnostics"]})
        derived_column = deepcopy(source.columns[-1]) | {"name": value_field, "label": value_field}
        if value_field == "percent_change":
            derived_column.update(unit_code="percent", unit_dimension="dimensionless", scale_to_base="0.01", measure_kind="rate", additive_axes=[], time_rollup="none")
        extra["source_metadata"]["value_field"] = value_field
        return self._save("analyze", args, ctx, rows, data, columns=source.columns + [derived_column], extra=extra,
            lineage=project_lineage({"row_lineage": result["row_lineage"]}))

    def _docs_read(self, args, ctx, manifest):
        from .quotes import read_frozen_passage
        from .documents import read_envelope
        from railway_engine.documents.search.projection import SearchError
        try:
            read=read_frozen_passage(self.connection,ctx,self.manifest_handle,args['passage_id'],args['offset'],args['max_chars'])
        except SearchError:
            raise CalculationError('ITEM_NOT_FOUND','The frozen passage is unavailable.') from None
        return read_envelope(read,ctx['source_asof'])

    def _docs_search(self, args, ctx, manifest):
        from railway_engine.documents.search.service import SearchService
        from .documents import search_envelope
        data = SearchService.for_task(self.connection,ctx,manifest['evidence_manifest_sha'],
                                      embedder=self.embedder).search_passages(**args)
        for hit in data['hits']:
            attribution=self.connection.execute('SELECT agent_v.document_attribution(%s,%s,%s)',
                (Jsonb(ctx),manifest['evidence_manifest_sha'],hit['passage_id'])).fetchone()[0]
            hit['issuer']=attribution['publisher']
            hit['issued_date']=attribution['publication_date']
        saved = self._save('docs_search',args,ctx,data['hits'],data)
        return search_envelope(saved['handle'],ctx['source_asof'],data,
            embedding_available=self.embedder is not None and not getattr(self.embedder,'unavailable',False))

    def metadata(self, ctx, result):
        if result['kind'] != 'docs_read': return {}
        w=result['data']; manifest=load(self.connection,ctx,self.manifest_handle)
        attribution=self.connection.execute('SELECT agent_v.document_attribution(%s,%s,%s)',
            (Jsonb(ctx),manifest['evidence_manifest_sha'],w['passage_id'])).fetchone()[0]
        source=dict(**{k:attribution[k] for k in ('source_id','title','publisher','edition_ref','known_from','publisher_url')},
            evidence_id=w['evidence_id'],kind='passage',locator=w['locator'],retention=w['retention'],
            display=w['display'],strength=w['strength'],flags=[],role='context')
        validator('schema/stream.schema.json#/$defs/Source').validate(source)
        return {'railway/sources':[source], 'railway/attribution':attribution}

    def _record_get(self, args, ctx, manifest):
        if args['record_id'] in manifest['representations'].get('project_roots',[]):
            from .projects import save_detail
            return save_detail(self,args,ctx)
        capture = next((c for c in manifest["captures"] if c["record_id"] == args["record_id"]), None)
        if capture is None:
            records = self.connection.execute("SELECT agent_v.manifest_rows(%s,%s,'records',%s::uuid[])",
                (Jsonb(ctx), manifest["evidence_manifest_sha"], [args["record_id"]])).fetchone()[0]
            if not records:
                raise CalculationError("ITEM_NOT_FOUND", "Record is outside the frozen task manifest.")
            evidence = self.connection.execute("SELECT agent_v.manifest_rows(%s,%s,'evidence',%s::uuid[])",
                (Jsonb(ctx), manifest["evidence_manifest_sha"], [r["evidence_id"] for r in records])).fetchone()[0]
            by_id = {e["id"]: e for e in evidence}
            if any(r["evidence_id"] not in by_id for r in records):
                raise CalculationError("ITEM_NOT_FOUND", "Frozen record evidence is unavailable.")
            details = [record_detail(r, by_id[r["evidence_id"]]) for r in records]
            limitations = []
            for detail in details:
                if detail["payload"]["table"] == "fact.money_flow" and detail["payload"]["row"]["kind"] == "contribution_reported":
                    limitations.append("EU contribution as reported; finality unknown")
            return self._save("record_get", args, ctx,
                [dict(row_id=d["record"]["id"], values={}, detail=d) for d in details],
                dict(record_id=args["record_id"], rows=details), limitations=limitations)
        record = capture["record"]
        record = dict(record, known_from=record["known_from"].replace("+00:00", "Z"), recorded_at=record["recorded_at"].replace("+00:00", "Z"))
        detail = dict(record=record, statement_role="observation", retention=capture["retention"],
            payload=dict(table="stats.observation", record=record, row=capture["observation"]))
        return self._save("record_get", args, ctx, [dict(row_id=record["id"], values={}, detail=detail)],
            dict(record_id=record["id"], rows=[detail]))
