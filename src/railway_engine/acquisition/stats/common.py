"""Shared lexical values and batch contract; no dataset dispatch."""

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

class SchemaDrift(ValueError):
    code = "SOURCE_SCHEMA_CHANGED"
    pause_source = True


def digest(value):
    return hashlib.sha256(
        json.dumps(
            value, sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode()
    ).hexdigest()


def period_range(period):
    if not re.fullmatch(r"\d{4}(-Q[1-4])?", period):
        raise SchemaDrift("Invalid native period")
    year = int(period[:4])
    month = 1 if len(period) == 4 else (int(period[-1]) - 1) * 3 + 1
    try:
        start = date(year, month, 1)
        end = (
            date(year + 1, 1, 1)
            if month == 10 or len(period) == 4
            else date(year, month + 3, 1)
        )
    except ValueError as exc:
        raise SchemaDrift("Invalid period range") from exc
    return {"start": start.isoformat(), "end": end.isoformat()}


def period_axis(first, last):
    frequency = "A" if len(first) == 4 else "Q"
    if len(first) != len(last):
        raise SchemaDrift("Mixed native grain")
    return [
        str(y) if frequency == "A" else f"{y}-Q{q}"
        for y in range(int(first[:4]), int(last[:4]) + 1)
        for q in ([1] if frequency == "A" else range(1, 5))
        if first <= (str(y) if frequency == "A" else f"{y}-Q{q}") <= last
    ]


def map_value(raw, obs_flag="", conf_status="", *, national=False):
    flags = list(dict.fromkeys(obs_flag.split() + conf_status.split()))
    normalized = (
        raw.strip().replace("\xa0", " ").replace(" ", "").replace(",", ".")
        if national
        else raw.strip()
    )
    letters = set("".join(flags).lower())
    missing = normalized in ("", ":", "..")
    if ("z" in letters or "c" in letters) and not missing:
        raise SchemaDrift("Numeric value conflicts with missing flag")
    if missing:
        reason = (
            "not_applicable"
            if "z" in letters
            else "suppressed"
            if "c" in letters
            else "not_observed"
        )
        return {
            "value_num": None,
            "value_raw": raw,
            "value_status": None,
            "missing_reason": reason,
            "missing_detail": None,
            "cell_flags": [],
            "flags": flags + ([":"] if normalized == ":" and ":" not in flags else []),
        }
    if (
        not re.fullmatch(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", normalized)
        or len(normalized) > 256
    ):
        raise SchemaDrift("Expected finite publisher decimal")
    number = format(Decimal(normalized), "f")
    number = number.removeprefix("+")
    if not re.fullmatch(r"-?(0|[1-9][0-9]*)(\.\d+)?", number):
        raise SchemaDrift("Decimal transport is invalid")
    status = (
        "estimated_publisher"
        if letters & {"e", "s", "f"}
        else "provisional"
        if "p" in letters
        else "observed"
    )
    return {
        "value_num": number,
        "value_raw": raw,
        "value_status": status,
        "missing_reason": None,
        "missing_detail": None,
        "cell_flags": ["break"] if "b" in letters else [],
        "flags": flags,
    }


def map_profile_value(raw, publisher_flags, rules, *, national=False):
    """Version 2 uses reviewed whole-code effects, with no dataset inference.

    Numeric text is parsed independently of flags. The full profile hash binds
    these effects; unknown codes fail closed. A multi-character code is never
    guessed to be a combination of individually familiar letters.
    """
    flags = list(dict.fromkeys(publisher_flags.split()))
    if any(code not in rules for code in flags):
        raise SchemaDrift("Unknown publisher flag semantics")
    result = map_value(raw, national=national)
    effects = [rules[code] for code in flags]
    reasons = {effect['missing_reason'] for effect in effects if effect['missing_reason'] is not None}
    if len(reasons) > 1:
        raise SchemaDrift("Conflicting publisher missing flags")
    if result['value_num'] is not None:
        if reasons:
            raise SchemaDrift("Numeric value conflicts with missing flag")
        rank = {'observed':0, 'provisional':1, 'estimated_publisher':2}
        result['value_status'] = max(
            ['observed'] + [effect['value_status'] for effect in effects if effect['value_status'] is not None],
            key=rank.get,
        )
    elif reasons:
        result['missing_reason'] = next(iter(reasons))
    result['flags'] = flags + [f for f in result['flags'] if f not in flags]
    result['cell_flags'] = list(dict.fromkeys(f for effect in effects for f in effect['cell_flags']))
    return result


@dataclass
class Cell:
    dimensions: dict
    period: str
    value_num: str | None
    value_raw: str | None
    value_status: str | None
    missing_reason: str | None
    missing_detail: str | None
    cell_flags: list
    flags: list
    attributes: dict
    locator: dict
    population_note: str | None

    @property
    def series_key(self):
        return ".".join(self.dimensions[k] for k in ("freq", "unit", "geo"))

    @property
    def valid_period(self):
        return period_range(self.period)

    def values(self):
        return {
            k: getattr(self, k)
            for k in (
                "value_num",
                "value_raw",
                "value_status",
                "missing_reason",
                "missing_detail",
                "cell_flags",
                "flags",
                "attributes",
            )
        }


class NativeCell(Cell):
    """Versioned key encoding preserves every native dimension without collisions."""

    @property
    def series_key(self):
        return "dims/1:" + json.dumps(list(self.dimensions.items()), ensure_ascii=False, separators=(",", ":"))


@dataclass
class Batch:
    dataset: str
    artifact_sha: str
    byte_count: int
    cells: list[Cell]
    counters: dict
    diagnostics: list
    config_digest: str
