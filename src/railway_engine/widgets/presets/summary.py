"""Display-only summaries over V's exact values; never calculate a new change."""
import re
from decimal import Decimal, ROUND_HALF_UP, localcontext

from railway_engine.contracts.display_labels import GEO_LABELS, UNIT_LABELS

from .markers import MARKERS


def _number(value, *, signed=False, percent=False):
    if percent:
        with localcontext() as context:
            context.prec = max(28, len(value) + 2)
            value = format(Decimal(value).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP), "f")
    sign = "-" if value.startswith("-") else "+" if signed else ""
    whole, dot, fraction = value.lstrip("-+").partition(".")
    return sign + re.sub(r"\B(?=(\d{3})+$)", ",", whole) + dot + fraction


def format_number(value, *, signed=False, percent=False):
    """Shared display-only formatting; exact cells remain untouched."""
    return _number(value, signed=signed, percent=percent).replace('-', '−')


def summary_text(fields):
    first, last = fields["_vw_first_value"], fields["_vw_last_value"]
    start, end = fields["_vw_first_period"], fields["_vw_last_period"]
    observed, expected = fields["_vw_observed"], fields["_vw_expected"]
    unit = fields["_vw_unit_label"]
    label = fields["_vw_series_label"]
    period = {"A": "year", "Q": "quarter", "M": "month"}.get(fields["_vw_frequency"], "period")
    prefix = f"{label}: " if label else ""
    first_text = _number(first) if first is not None else fields["_vw_first_missing_label"]
    last_text = _number(last) if last is not None else fields["_vw_last_missing_label"]
    first_text += f" {unit}" if unit and first is not None else ""
    if start == end:
        coverage = f"Only one {period} observed" if observed else f"No {period} observed"
        return f"{prefix}{first_text} in {start}. {coverage}; change unavailable."
    text = f"{prefix}From {first_text} in {start} to {last_text} in {end}"
    # If the first endpoint is missing, attach the unit to the available endpoint.
    if first is None and last is not None and unit:
        text = f"{prefix}From {first_text} in {start} to {last_text} {unit} in {end}"
    difference, percent = fields["_vw_difference"], fields["_vw_percent_change"]
    if difference is not None:
        change = f"{_number(percent, signed=True, percent=True)}%" if percent is not None else "percentage unavailable"
        text += f": {_number(difference, signed=True)} ({change})."
    else:
        reason = fields["_vw_change_unavailable"] or "endpoints unavailable"
        text += f". Change unavailable: {reason.rstrip('.')}" + "."
    plural = period if expected == 1 else period + "s"
    if observed == expected:
        return text + f" All {expected} {plural} observed."
    return text + f" {observed} of {expected} {plural} observed; {expected - observed} missing."


def summary_fields(item, summary, source, unit_code):
    first, last = item["first"], item["last"]
    label = " / ".join(
        GEO_LABELS.get(str(value), str(value)) if key == "geo" else str(value)
        for key, value in item["series"].items()
    )

    def change(recipe):
        row = next((row for row in summary[recipe]["rows"] if row["row_id"] == last["row_id"]), None)
        return row["cells"][recipe]["value"] if row else None

    def missing_label(endpoint):
        cell = endpoint["cell"]
        return MARKERS[cell["missing_reason"]]["label"] if cell["value"] is None else None

    refusal = next((r for r in summary["difference"]["refused"] if r["series"] == item["series"]), None)
    fields = {
        "_vw_kind": "summary", "_vw_series_label": label,
        "_vw_first_period": first["period"], "_vw_last_period": last["period"],
        "_vw_first_value": first["cell"]["value"], "_vw_last_value": last["cell"]["value"],
        "_vw_difference": change("difference"), "_vw_percent_change": change("percent_change"),
        "_vw_observed": item["observed"], "_vw_expected": item["expected"],
        "_vw_unit_code": unit_code, "_vw_unit_label": UNIT_LABELS.get(unit_code, unit_code),
        "_vw_frequency": source.frequency,
        "_vw_first_missing_label": missing_label(first), "_vw_last_missing_label": missing_label(last),
        "_vw_change_unavailable": refusal["detail"] if refusal else None,
    }
    return fields | {"_vw_text": summary_text(fields)}


def single_period_summary(source):
    """One-period execution already passed V's display guards; no comparison exists."""
    series = []
    for row in source.table:
        cell = row["cells"][source.value_field]
        endpoint = {"period": row["values"][source.period_field], "row_id": row["row_id"], "cell": cell}
        series.append({
            "series": {key: row["values"][key] for key in source.series_key},
            "first": endpoint, "last": endpoint,
            "observed": int(cell["value"] is not None),
            "expected": int(cell["missing_reason"] not in ("not_applicable", "outside_span")),
        })
    return {"series": series, "difference": {"rows": [], "refused": []}, "percent_change": {"rows": [], "refused": []}}
