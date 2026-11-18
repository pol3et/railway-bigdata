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
        if result['render_tables'].get('presentation_version') == 2:
            from railway_engine.runtime.loop.measures import subject
            return f"{subject(row['values'])}: the value of {result['render_tables']['label']} in {row['values']['period']} was {{{ref}}} {unit}." + note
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


def derived_title(result, *, legacy=False):
    from railway_engine.runtime.loop.statistics_subject import subject
    rows = result["data"]
    geos = sorted({subject(result, r) for r in rows})
    periods = sorted({r["values"]["period"] for r in rows})
    if not periods:
        raise CalculationError("ITEM_NOT_FOUND", "No statistical rows to draw.")
    span = periods[0] if len(periods) == 1 else f"{periods[0]}–{periods[-1]}"
    from railway_engine.runtime.loop.measures import measure
    label = measure(result)['label'] if result['render_tables'].get('presentation_version') == 2 else result['render_tables'].get('label', 'Rail statistics')
    if legacy:
        return f"{label}: {', '.join(geos)} ({span})"[:120]
    names = ', '.join(sorted({subject(result, r, display=True) for r in rows}))
    return f"{label}: {names}, {span}"[:120]


def is_derived_title(title, result):
    """Accept frozen legacy titles without rewriting their spec or hash."""
    return title in (derived_title(result), derived_title(result, legacy=True))


def check_widget(full, source_result, versions, context):
    """No modified values enter the live line chart. VW owns deterministic IR."""
    if not full["ok"]:
        return
    if not is_derived_title(full["spec"]["title"], source_result):
        raise CalculationError("CHECK_FAILED:widget_title:source_mismatch", "Widget title is not derived from the selected evidence.")
    expected = {r["row_id"]: r for r in source_result["data"]}
    rows = full["execution"]["table"]
    if len(rows) != len(expected) or any(r != expected.get(r["row_id"]) for r in rows):
        raise CalculationError("CHECK_FAILED:widget_values:source_mismatch", "Chart values differ from frozen observations.")
    # Re-materialize from the immutable version and source; this also checks
    # calculated summary text, cell values and country labels before commit.
    from railway_engine.tools.workspace.rendering import materialize
    checked = materialize(versions, versions.read(context, full["spec"]["id"], full["version"]["version"]), context)
    if checked["presentation"] != full["presentation"]:
        raise CalculationError("CHECK_FAILED:widget_presentation:version_mismatch", "Widget presentation differs from the checked version.")
