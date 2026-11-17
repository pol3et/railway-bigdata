"""A narrow comparison grammar: reference, value, subject and direction checks."""
from copy import deepcopy

from railway_engine.calculations import CalculationError
from railway_engine.calculations.contracts import validator
from railway_engine.contracts.display_labels import GEO_LABELS


def claim_template(result, row, field, ref="v1"):
    if result['kind'] == 'analysis' and result['render_tables'].get('pipeline_sha256'):
        from railway_engine.runtime.loop.presentation import cell_claim_template
        return cell_claim_template(result, row, field, ref)
    if result["kind"] == "stats_query" and field == "value":
        cell = row["cells"][field]
        if cell["value"] is None or "partial" in cell["cell_flags"]:
            raise ValueError("Missing or partial values cannot support a native numeric claim.")
        unit = next(c["unit_code"] for c in result["columns"] if c["name"] == field)
        note = {"observed": "", "provisional": " Publisher status: provisional.",
                "estimated_publisher": " Publisher status: estimated by publisher."}.get(cell["value_status"])
        if note is None or "derived" in cell["cell_flags"]:
            raise ValueError("Only native publisher values support observed claims.")
        if "break" in cell["cell_flags"]:
            note += " Publisher marks a break in series."
        return f"{row['values']['geo']}: {result['render_tables']['label']} in {row['values']['period']} was {{{ref}}} {unit}." + note
    calc = result["render_tables"].get("calculation")
    if result["kind"] != "analysis" or not calc or field != calc["arguments"]["recipe"]:
        raise ValueError("Only recorded period comparisons can support this answer.")
    args = calc["arguments"]
    label = result["render_tables"]["label"]
    unit = next(c["unit_code"] for c in result["columns"] if c["name"] == field)
    measure = "change" if field == "difference" else "percentage change"
    subject = row["values"]["geo"]
    groups = [d for d in calc.get("diagnostics", []) if row["row_id"] in d["row_ids"]
              and d["code"] in ("MATCHED_GROUP", "WHOLE_GROUP")]
    partial = "partial" in row.get("cells", {}).get(field, {}).get("cell_flags", [])
    if len(groups) > 1 or (partial and (not groups or groups[0]["code"] != "MATCHED_GROUP")):
        raise ValueError("Partial group claims require the server's named membership and coverage.")
    if groups:
        subject = groups[0]["message"]
    return f"{subject}: {measure} in {label} from {args['from_period']} to {args['to_period']} was {{{ref}}} {unit}."


def validate_answer(draft, resolve, *, manifest_handle, widgets, scope, source, analysis):
    from railway_engine.runtime.loop.statistics_scope import check_results, limitations
    checked = check_results(scope, source, analysis)
    if manifest_handle != scope.manifest_handle:
        raise ValueError("Answer manifest differs from the trusted request.")
    validator("schema/answer.schema.json").validate(draft)
    result = deepcopy(draft)
    native = scope.recipe == "lookup"
    target = source if native else analysis
    if native and (checked.status != "completed" or len(widgets) != 1):
        raise ValueError("Only a complete native cell supports a key-number answer.")
    if (draft["status"] not in ("completed", "partial") or draft["answer_type"] != ("key_number" if native else "comparison")
        or draft["verdicts"] or draft["question"] or draft["next_actions"] or draft["coverage"] or draft["limitations"]
        or draft["reason"] or not widgets or draft["widget_refs"] != widgets):
        raise ValueError("Answer is outside the implemented statistics checks.")
    seen = set(); claim_ids = set()
    expected_refs = {(target["handle"], row["row_id"], "value" if native else scope.recipe) for row in target["data"]}
    for claim in result["claims"]:
        if (claim["relation"] != ("observed" if native else "derived") or claim["quote_refs"] or claim["corroborated_by"]
            or claim["independence"] is not None or len(claim["value_refs"]) != 1):
            raise ValueError("Only checked period-change claims are available.")
        ref = claim["value_refs"][0]
        if claim["id"] in claim_ids or (ref["handle"], ref["row_id"], ref["column"]) not in expected_refs:
            raise ValueError("Claims must uniquely cover the checked requested calculations.")
        claim_ids.add(claim["id"])
        stored = resolve(ref["handle"])
        if stored != target:
            raise ValueError("Claim handle differs from the checked analysis.")
        if stored["render_tables"].get("manifest_handle") != manifest_handle:
            raise ValueError("Reference belongs to another task.")
        row = next((r for r in stored["data"] if r["row_id"] == ref["row_id"]), None)
        if row is None or row["values"].get(ref["column"]) is None:
            raise ValueError("Referenced value is absent.")
        key = (ref["handle"], ref["row_id"], ref["column"])
        if key in seen or set(claim["evidence_ids"]) != set(row["evidence_ids"]):
            raise ValueError("Evidence differs from calculation inputs.")
        seen.add(key)
        expected = claim_template(stored, row, ref["column"], ref["ref"])
        if claim["text"] != expected:
            raise ValueError("Unbound number or unchecked comparison subject/direction.")
        claim["text"] = expected.replace("{"+ref["ref"]+"}", row["values"][ref["column"]])
    if seen != expected_refs:
        raise ValueError("Answer omits a successful requested calculation.")
    result["status"] = checked.status
    result["coverage"] = list(checked.coverage)
    result["limitations"] = limitations(scope)
    validator("schema/answer.schema.json").validate(result)
    return result


def derived_title(result, *, legacy=False):
    rows = result["data"]
    geos = sorted({r["values"]["geo"] for r in rows})
    periods = sorted({r["values"]["period"] for r in rows})
    if not periods:
        raise CalculationError("ITEM_NOT_FOUND", "No statistical rows to draw.")
    span = periods[0] if len(periods) == 1 else f"{periods[0]}–{periods[-1]}"
    label = result['render_tables'].get('label', 'Rail statistics')
    if legacy:
        return f"{label}: {', '.join(geos)} ({span})"[:120]
    names = ', '.join(GEO_LABELS.get(geo, geo) for geo in geos)
    return f"{label}: {names}, {span}"[:120]


def is_derived_title(title, result):
    """Accept frozen legacy titles without rewriting their spec or hash."""
    return title in (derived_title(result), derived_title(result, legacy=True))


def check_widget(full, source_result, versions, context):
    """No modified values enter the live line chart. VW owns deterministic IR."""
    if not full["ok"]:
        return
    if not is_derived_title(full["spec"]["title"], source_result):
        raise CalculationError("INVALID_ARGUMENT", "Widget title is not derived from the selected evidence.")
    expected = {r["row_id"]: r for r in source_result["data"]}
    rows = full["execution"]["table"]
    if len(rows) != len(expected) or any(r != expected.get(r["row_id"]) for r in rows):
        raise CalculationError("INVALID_ARGUMENT", "Chart values differ from frozen observations.")
    # Re-materialize from the immutable version and source; this also checks
    # calculated summary text, cell values and country labels before commit.
    from railway_engine.tools.workspace.rendering import materialize
    checked = materialize(versions, versions.read(context, full["spec"]["id"], full["version"]["version"]), context)
    if checked["presentation"] != full["presentation"]:
        raise CalculationError("INVALID_ARGUMENT", "Widget presentation differs from the checked version.")
