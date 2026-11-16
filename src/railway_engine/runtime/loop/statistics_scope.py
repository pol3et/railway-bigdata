"""Host-owned native scope admission and complete stored-result checks."""
from dataclasses import dataclass, asdict
from decimal import Decimal

from railway_engine.catalogue import Catalogue, CatalogueError
from railway_engine.catalogue.service import periods
from railway_engine.runtime.routing.statistics import RequestSlots, ScopeError


@dataclass(frozen=True)
class RequestScope(RequestSlots):
    metric_version_id: str
    binding_id: str
    binding_version_id: str
    unit_code: str
    comparability_class: str
    manifest_handle: str
    full_published_range: bool = False


@dataclass(frozen=True)
class ScopeCheck:
    status: str
    finish_reason: str
    coverage: tuple
    missing_cells: tuple[tuple[str, str, str], ...]
    successful_countries: tuple[str, ...]
    refused_countries: tuple[str, ...]


def mismatch(message="Executed scope differs from the trusted request scope."):
    raise ScopeError("REQUEST_SCOPE_MISMATCH", message)


def bind_scope(slots: RequestSlots, *, manifest: dict, manifest_handle: str, binding_id=None) -> RequestScope:
    cat = Catalogue(manifest["catalogue"])
    assumptions = list(slots.assumptions)
    # Complete publisher snapshots synthesize missing positions on the global
    # dataset axis. The frozen selector identifies those positions without
    # confusing them with real publisher rows whose values are suppressed.
    absent_rows = {c["record_id"] for c in manifest.get("captures", ())
                   if c.get("selector", {}).get("selector_type") == "csv_cell"
                   and c["selector"].get("row_ordinal") == 0}
    try:
        metric = cat._metric(slots.metric_id)
        bindings = [b for b in cat.bindings.values() if b["metric_id"] == metric["id"]
                    and (binding_id is None or b['binding_key'] == binding_id)
                    and (slots.publisher_id is None or b["publisher_id"] == slots.publisher_id)
                    and (slots.frequency is None or b["frequency"] == slots.frequency)]
        if not bindings:
            raise ScopeError("NO_EVIDENCE", "No accepted native binding is held for the requested measure and publisher.")
        frequency = slots.frequency
        if frequency is None:
            rules = [r for r in cat.snapshot["rules"] if r["status"] == "accepted" and r["use_when"] == "always"
                     and r["binding_id"] in {b["id"] for b in bindings}]
            if not rules:
                raise ScopeError("REQUEST_SCOPE_UNRESOLVED", "No accepted native frequency preference is held.")
            ordinal = min(r["ordinal"] for r in rules)
            frequencies = {r["conditions"]["frequency"] for r in rules if r["ordinal"] == ordinal}
            if len(frequencies) != 1:
                raise ScopeError("REQUEST_SCOPE_AMBIGUOUS", "Native frequency preference needs a choice.")
            frequency = frequencies.pop()
            assumptions.append(f"Using preferred native frequency {frequency}.")
        bindings = [b for b in bindings if b["frequency"] == frequency]
        named = binding_id
        if slots.publisher_id:
            if len(bindings) != 1:
                raise ScopeError("REQUEST_SCOPE_AMBIGUOUS", "Publisher has multiple native definitions; choose one.")
            named = bindings[0]["binding_key"]
        available_geos = {geo for binding in bindings for geo in cat._geos(binding)}
        missing_geos = sorted(set(slots.geos) - available_geos)
        if missing_geos:
            raise ScopeError("REQUEST_SCOPE_UNRESOLVED", "No published country series for " + ", ".join(missing_geos) + ". Available countries: " + ", ".join(sorted(available_geos)) + ".")
        def held_periods(binding, geos):
            ids = {s["id"] for s in cat._series(binding)
                   if s["dimensions"][binding["dimension_map"]["geo"]] in geos}
            # Include published missing cells: defaulting to observed endpoints
            # would silently hide suppression and incomplete historical coverage.
            return sorted({o["period_key"] for o in cat.snapshot["observations"]
                           if o["series_id"] in ids and o.get("record_id") not in absent_rows})

        held = [held_periods(b, slots.geos) for b in bindings]
        held = [axis for axis in held if axis]
        if not held and (slots.period_from is None or slots.period_to is None):
            raise ScopeError("NO_EVIDENCE", "No observations are held for the selected binding.")
        first = slots.period_from or min(axis[0] for axis in held)
        last = slots.period_to or max(axis[-1] for axis in held)
        chosen = cat.select_binding(slots.metric_id, list(slots.geos), frequency, first, last, binding_id=named)
        full_range = slots.period_from is None and slots.period_to is None
        if full_range:
            binding = cat._binding(chosen["binding_id"])
            axis = held_periods(binding, slots.geos)
            if not axis:
                raise ScopeError("NO_EVIDENCE", "No published periods are held for the requested countries.")
            first, last = axis[0], axis[-1]
            for geo in slots.geos:
                native = held_periods(binding, (geo,))
                names = [t["term"] for t in cat.terms if t["target_kind"] == "code" and t["target_key"] == geo
                         and t.get("language") == "en" and t["term"].casefold() != geo.casefold()]
                country = min(names, key=lambda name: (len(name), name)) if names else geo
                if native:
                    assumptions.append(f"{metric['label']}: covering {native[0]}–{native[-1]}, the full published range for {country} ({frequency}).")
        periods(frequency, first, last)
        if first > last or (first == last and slots.recipe != "lookup"):
            raise ScopeError("REQUEST_SCOPE_UNRESOLVED", "A change needs two distinct ordered native periods.")
        if chosen["conversion_scale"] != "1" or chosen["conversion_offset"] != "0":
            raise ScopeError("REQUEST_SCOPE_UNRESOLVED", "The requested binding requires an unavailable conversion.")
        return RequestScope(**(asdict(slots) | dict(period_from=first, period_to=last, frequency=frequency,
            publisher_id=chosen["publisher_id"], assumptions=tuple(assumptions))), metric_version_id=metric["id"],
            binding_id=chosen["binding_id"], binding_version_id=chosen["binding_version_id"], unit_code=chosen["unit"],
            comparability_class=chosen["comparability_class"], manifest_handle=manifest_handle, full_published_range=full_range)
    except CatalogueError as exc:
        code = "REQUEST_SCOPE_AMBIGUOUS" if exc.code.startswith("AMBIGUOUS") else "REQUEST_SCOPE_UNRESOLVED"
        raise ScopeError(code, "No single accepted native scope matches; rephrase with a supported measure, countries and periods.") from exc


def admit_call(scope: RequestScope, name: str, arguments: dict, *, source_handle: str | None) -> None:
    a = arguments
    if name == "stats_query":
        if (a["metric_id"] not in (scope.metric_id, scope.metric_version_id)
            or len(a["geo"]) != len(scope.geos) or set(a["geo"]) != set(scope.geos)
            or a["frequency"] != scope.frequency or a["period_from"] != scope.period_from or a["period_to"] != scope.period_to
            or a["binding_id"] not in (None, scope.binding_id, scope.binding_version_id)
            or a["rollup_to"] is not None or a["other_publishers"] != "none" or a["as_of"] is not None
            or a["dim1"] is not None or a["dim2"] is not None or a["values1"] or a["values2"]
            or a["group_by"] not in ([], ["geo"])):
            mismatch()
    elif name == "analyze":
        if (scope.recipe == "lookup" or not source_handle or a["handle"] != source_handle or a["recipe"] != scope.recipe
            or a["from_period"] != scope.period_from or a["to_period"] != scope.period_to or a["per"] != ["geo"]
            or a["left_row_id"] is not None or a["right_row_id"] is not None or a["base_period"] is not None):
            mismatch()
    elif name == "render_widget":
        if not source_handle or a["handle"] != source_handle or a["preset"] != ("key_number" if scope.recipe == "lookup" else "line") or a["title"] is not None:
            mismatch()


def check_source(scope, source):
    extra = source["render_tables"]
    if source["kind"] != "stats_query" or extra.get("manifest_handle") != scope.manifest_handle:
        mismatch()
    admit_call(scope, "stats_query", extra["query_ref"]["arguments"], source_handle=None)
    metadata, binding = extra["source_metadata"], extra["binding"]
    if (extra["query_ref"]["tool"] != "stats_query" or metadata["metric_id"] not in (scope.metric_id, scope.metric_version_id)
        or metadata["frequency"] != scope.frequency or metadata["definition_id"] != scope.comparability_class
        or metadata["value_field"] != "value" or metadata["period_field"] != "period"
        or list(metadata["series_key"]) != ["geo"] or list(metadata["row_key"]) != ["geo", "period"]
        or binding["binding_id"] != scope.binding_id or binding["binding_version_id"] != scope.binding_version_id
        or binding["publisher_id"] != scope.publisher_id or binding["unit"] != scope.unit_code
        or next((c["unit_code"] for c in source["columns"] if c["name"] == "value"), None) != scope.unit_code):
        mismatch()
    axis = periods(scope.frequency, scope.period_from, scope.period_to)
    expected = {(geo, p) for geo in scope.geos for p in axis}
    rows, ids = {}, set()
    for row in source["data"]:
        key = row["values"]["geo"], row["values"]["period"]
        if key in rows or row["row_id"] in ids or key not in expected:
            mismatch("Duplicate or unexpected row in requested scope.")
        cell = row["cells"]["value"]
        if cell["value"] != row["values"]["value"]:
            mismatch()
        if cell["value"] is not None and (not row["evidence_ids"] or not extra["row_lineage"].get(row["row_id"])):
            mismatch("Observed scope cell lacks lineage.")
        rows[key] = row; ids.add(row["row_id"])
    if set(rows) != expected:
        mismatch("Stored result does not account for the entire requested scope grid.")
    return rows, axis


def check_results(scope: RequestScope, source: dict, analysis: dict | None) -> ScopeCheck:
    rows, axis = check_source(scope, source)
    if scope.recipe == "lookup":
        from railway_engine.calculations.core import Source, lookup
        from railway_engine.calculations import CalculationError
        if analysis is not None or len(scope.geos) != 1 or scope.period_from != scope.period_to:
            mismatch("Native lookup cannot carry a comparison or multiple cells.")
        extra = source["render_tables"]
        metadata = dict(extra["source_metadata"])
        metadata.update(series_key=tuple(metadata["series_key"]), row_key=tuple(metadata["row_key"]))
        try:
            row = lookup(Source(source["data"], source["columns"], extra["row_lineage"], **metadata),
                         geo=scope.geos[0], period=scope.period_from)
        except CalculationError as exc:
            mismatch(str(exc))
        cell = row["cells"]["value"]
        reason = cell["missing_reason"] if cell["value"] is None else "partial_value" if "partial" in cell["cell_flags"] else None
        state = reason if reason in ("not_observed", "not_covered", "source_failed", "not_known_at_date") else "refused" if reason else "covered"
        detail = f"{scope.period_from}: {reason or cell['value_status']}"
        if cell.get("missing_detail"):
            detail += "; " + cell["missing_detail"]
        coverage = (dict(scope=scope.geos[0], state=state, detail=detail[:2000], fetch_candidates=[]),)
        return ScopeCheck("refused" if reason else "completed", "LOOKUP_" + reason.upper() if reason else "answered",
            coverage, ((scope.geos[0], scope.period_from, reason),) if reason else (),
            () if reason else scope.geos, scope.geos if reason else ())
    missing, partial, useful, na = [], [], 0, 0
    for (geo, period), row in sorted(rows.items()):
        cell = row["cells"]["value"]
        if cell["value"] is None:
            reason = cell["missing_reason"] or "not_observed"
            if reason == "not_applicable":
                na += 1
            else:
                missing.append((geo, period, reason))
        else:
            useful += 1
            if "partial" in cell["cell_flags"]:
                partial.append((geo, period, "partial value"))
    if not useful:
        raise ScopeError("NO_EVIDENCE", "No useful observations are held in the requested scope.")
    successful, refused = set(), {}
    if analysis is not None:
        extra = analysis["render_tables"]
        if analysis["kind"] != "analysis" or extra.get("manifest_handle") != scope.manifest_handle:
            mismatch()
        admit_call(scope, "analyze", extra["calculation"]["arguments"], source_handle=source["handle"])
        if extra["binding"] != source["render_tables"]["binding"]:
            mismatch()
        for refusal in extra["calculation"]["refused"]:
            geo = refusal["series"].get("geo")
            if geo not in scope.geos or geo in refused or set(refusal["series"]) != {"geo"}:
                mismatch()
            refused[geo] = refusal["reason"]
        rowids = set()
        for row in analysis["data"]:
            geo = row["values"]["geo"]
            if geo not in scope.geos or geo in successful or geo in refused or row["row_id"] in rowids:
                mismatch()
            ends = [rows[geo, p] for p in (scope.period_from, scope.period_to)]
            if row["values"].get(scope.recipe) is None or row["values"].get("period") != scope.period_to:
                mismatch()
            lineage = extra["row_lineage"].get(row["row_id"], [])
            if {e["record_id"] for e in lineage if e["role"] == "endpoint"} != {r["row_id"] for r in ends}:
                mismatch("Calculation scope lacks the exact requested endpoint lineage.")
            if not set().union(*(set(r["evidence_ids"]) for r in ends)) <= set(row["evidence_ids"]):
                mismatch()
            successful.add(geo); rowids.add(row["row_id"])
        if successful | set(refused) != set(scope.geos):
            mismatch("Every country must have its requested calculation or an explicit refusal.")
        for geo in scope.geos:
            cells = [rows[geo, p]["cells"]["value"] for p in (scope.period_from, scope.period_to)]
            reason = ("ENDPOINT_MISSING" if any(c["value"] is None for c in cells) else
                      "PARTIAL_ENDPOINT" if any("partial" in c["cell_flags"] for c in cells) else
                      "BASE_ZERO" if scope.recipe == "percent_change" and Decimal(cells[0]["value"]) == 0 else None)
            if refused.get(geo) != reason:
                mismatch("Calculation refusal disagrees with the requested endpoint cells.")
    coverage = []
    for geo in scope.geos:
        observed = [p for p in axis if rows[geo, p]["cells"]["value"]["value"] is not None]
        applicable = sum(rows[geo, p]["cells"]["value"]["missing_reason"] != "not_applicable" for p in axis)
        gaps = [m for m in missing + partial if m[0] == geo]
        detail = f"{len(observed)}/{applicable} applicable observations; observed {observed[0] if observed else 'none'}–{observed[-1] if observed else 'none'}."
        if geo in refused:
            detail += f" Requested {scope.recipe} {scope.period_from}–{scope.period_to} refused: {refused[geo]}; no endpoint substitution."
        coverage.append(dict(scope=f"{geo}: {scope.metric_id} {scope.frequency} {scope.period_from}–{scope.period_to}",
            state="partial" if gaps or geo in refused else "covered", detail=detail, fetch_candidates=[]))
        # Group only adjacent requested periods with identical reasons; no truncation.
        groups = []
        for _, p, reason in sorted(gaps):
            if groups and groups[-1][2] == reason and axis.index(p) == axis.index(groups[-1][1]) + 1:
                groups[-1] = (groups[-1][0], p, reason)
            else:
                groups.append((p, p, reason))
        for first, last, reason in groups:
            coverage.append(dict(scope=geo, state="partial", detail=f"{first}–{last}: {reason}.", fetch_candidates=[]))
    if len(coverage) > 100 or any(len(c["detail"]) > 2000 or len(c["scope"]) > 2000 for c in coverage):
        raise ScopeError("REQUEST_SCOPE_TOO_LARGE", "The requested coverage exceeds the supported answer size; choose a smaller range.")
    status = "partial" if missing or partial or refused else "completed"
    return ScopeCheck(status, "PARTIAL_COVERAGE" if status == "partial" else "answered", tuple(coverage),
        tuple(missing), tuple(sorted(successful)), tuple(sorted(refused)))


def coverage_gaps(check):
    # The stream's 100-item bound matches the already checked grouped answer rows.
    return [dict(subject=row["scope"], needed=row["detail"], candidates=[], action="fetch")
            for row in check.coverage if row["state"] != "covered"
            and check.finish_reason not in ("LOOKUP_SUPPRESSED", "LOOKUP_NOT_APPLICABLE")]


def limitations(scope):
    if scope.recipe == "lookup":
        return list(scope.assumptions) + [
            f"Requested {scope.metric_id}, {scope.geos[0]}, {scope.frequency}, {scope.period_from}; unit {scope.unit_code}; binding {scope.binding_id}.",
            "Native publisher value; no conversion, interpolation or publisher substitution."]
    return list(scope.assumptions) + [
        f"Requested {scope.metric_id}, {', '.join(scope.geos)}, {scope.frequency}, {scope.period_from}–{scope.period_to}; unit {scope.unit_code}; binding {scope.binding_id}.",
        "Other publishers not checked; native definitions are not combined or interpolated.",
        "The chart shows the visual country gap; reported changes compare exact requested periods within each country.",
        "Only reference, equality, subject and period-direction checks are implemented."]


def check_chart(scope, full, source, ref):
    from railway_engine.runtime.routing.checks import is_derived_title
    check_source(scope, source)
    if not full.get("ok") or full.get("spec", {}).get("id") != ref["widget_id"] or full.get("version", {}).get("version") != ref["version"]:
        mismatch("Chart version differs from the admitted scope.")
    if not is_derived_title(full["spec"]["title"], source):
        mismatch("Chart title differs from the admitted scope.")
    if scope.recipe == "lookup" and full["spec"]["view"]["preset"] != "key_number":
        mismatch("Native lookup requires a key-number view.")
    sources = full["spec"]["sources"]
    if len(sources) != 1 or sources[0]["handle"] != source["handle"] or sources[0]["query_ref"] != source["render_tables"]["query_ref"]:
        mismatch("Chart source differs from the admitted scope.")
    expected = {row["row_id"]: row for row in source["data"]}
    actual = full["execution"]["table"]
    if len(actual) != len(expected) or any(row != expected.get(row["row_id"]) for row in actual):
        mismatch("Chart rows differ from the requested scope grid.")
