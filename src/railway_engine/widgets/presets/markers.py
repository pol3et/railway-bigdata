"""Closed, renderer-neutral marker names. Colours come from U's theme."""

MARKERS = {
    "observed": {"symbol": "", "label": "Observed", "pattern": "solid"},
    "provisional": {"symbol": "p", "label": "Provisional", "pattern": "tick"},
    "estimated_publisher": {
        "symbol": "e",
        "label": "Publisher estimate",
        "pattern": "hatch",
    },
    "estimated_chart_read": {
        "symbol": "≈",
        "label": "Chart read",
        "pattern": "diamond",
    },
    "filled": {"symbol": "f", "label": "Filled", "pattern": "outline"},
    "break": {"symbol": "b", "label": "Break in series", "pattern": "tick"},
    "partial": {"symbol": "", "label": "Partial total", "pattern": "tint"},
    "derived": {"symbol": "ƒ", "label": "Derived", "pattern": "solid"},
    "not_observed": {"symbol": "", "label": "Not reported", "pattern": "hatch"},
    "not_applicable": {"symbol": "n/a", "label": "Not applicable", "pattern": "none"},
    "not_covered": {"symbol": "", "label": "Not held", "pattern": "solid"},
    "not_yet_published": {
        "symbol": "◷",
        "label": "Not yet published",
        "pattern": "clock",
    },
    "outside_span": {"symbol": "—", "label": "Outside the series", "pattern": "none"},
    "not_known_at_date": {
        "symbol": "▦◷",
        "label": "Not known at this date",
        "pattern": "calendar_clock",
    },
    "suppressed": {"symbol": "", "label": "Suppressed", "pattern": "dots"},
    "source_failed": {"symbol": "!", "label": "Source failed", "pattern": "failed"},
    "undefined_calculation": {
        "symbol": "⚠",
        "label": "Cannot calculate",
        "pattern": "warning",
    },
    "undefined_precision": {
        "symbol": "▦",
        "label": "Insufficient date precision",
        "pattern": "calendar",
    },
    "below_coverage_floor": {
        "symbol": "",
        "label": "Below coverage floor",
        "pattern": "floor",
    },
    "incomplete_period": {
        "symbol": "▥",
        "label": "Incomplete period",
        "pattern": "segmented",
    },
}
