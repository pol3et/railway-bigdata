"""Publisher symbols and exact printed decimals. No float arithmetic on values."""

import re
import unicodedata
from decimal import Decimal, localcontext

FAMILIES = {
    "german_official": "de",
    "destatis": "de",
    "de": "de",
    "austrian_official": "de",
    "statistik_austria": "de",
    "hungarian_official": "hu",
    "ksh": "hu",
    "hu": "hu",
}
SCALES = [
    (r"\b(?:Mrd\.?|milliárd|billion|bn)(?!\w)", "1000000000"),
    (r"\b(?:Mio\.?|millió|million)(?!\w)", "1000000"),
    (r"\b(?:ezer|thousand|Tsd\.?)(?!\w)", "1000"),
]
UNITS = [
    (r"%|\b(?:percent|Prozent|százalék)\b", "%"),
    (r"€|\bEUR\b", "EUR"),
    (r"\b(?:HUF|Ft)\b", "HUF"),
    (r"\b(?:km|kilometres?|Kilometer)\b", "km"),
    (r"\b(?:tonnes?|Tonnen|tonna)\b", "t"),
]
NUMBER = re.compile(r"^[+-]?(?:\d+(?:[., ]\d+)*)$")


def nfc(text):
    return (
        unicodedata.normalize("NFC", text).replace("\u00a0", " ").replace("\u202f", " ")
    )


def unit_hint(text):
    text = nfc(text or "")
    unit = next(
        (unit for pattern, unit in UNITS if re.search(pattern, text, re.IGNORECASE)),
        None,
    )
    scale = next(
        (scale for pattern, scale in SCALES if re.search(pattern, text, re.IGNORECASE)),
        "1",
    )
    return (unit or "unknown", scale) if unit or scale != "1" else None


def numeric_text(text):
    for pattern, _ in UNITS + SCALES:
        text = re.sub(pattern, "", text, flags=re.IGNORECASE)
    return text.strip()


def parse_number(text, locale, family, *, column_context=False):
    raw = text
    text = nfc(text).strip().replace("−", "-")
    family = FAMILIES.get(family)
    result = {
        "value_num": None,
        "value_kind": "missing",
        "missing_reason": "not_observed",
        "publisher_status": None,
        "symbol_raw": None,
        "flags": [],
    }
    flags = result["flags"]
    if not text:
        result.update(value_kind="empty", symbol_raw="")
        flags.append("empty_cell")
        return result
    if text in {"–", "—", "-"} and family:
        result.update(
            value_num="0",
            value_kind="number",
            missing_reason=None,
            publisher_status="observed",
            symbol_raw=raw,
        )
        flags.append("symbol_zero")
        return result
    symbols = {
        "de": {
            ".": ("not_observed", "symbol_dot"),
            "...": ("not_yet_published", None),
            "/": ("suppressed", None),
            "x": ("not_applicable", "not_applicable"),
        },
        "hu": {
            "..": ("not_observed", None),
            "...": ("suppressed", None),
            "x": ("not_applicable", "not_applicable"),
        },
    }
    if text in symbols.get(family, {}):
        reason, flag = symbols[family][text]
        result.update(missing_reason=reason, symbol_raw=raw)
        if flag:
            flags.append(flag)
        return result
    status = "observed"
    if family == "de" and text.startswith("(") and text.endswith(")"):
        text = text[1:-1].strip()
        flags.append("low_reliability")
    if family == "hu" and re.search(r"\s*[+R]$", text):
        marker = text[-1]
        text = text[:-1].strip()
        result["symbol_raw"] = marker
        if marker == "+":
            status = "provisional"
        else:
            flags.append("revised")
    hint = unit_hint(text)
    text = numeric_text(text)
    if not NUMBER.fullmatch(text):
        result["symbol_raw"] = raw
        flags.append("symbol_unresolved")
        return result
    locale = locale.lower().split("-")[0].split("_")[0]
    if locale not in {"de", "hu", "en"}:
        flags.append("locale_unresolved")
        return result
    # A single dot followed by three digits has two plausible readings.
    if re.fullmatch(r"[+-]?\d{1,3}\.\d{3}", text) and not column_context:
        flags.append("ambiguous_number")
        return result
    decimal, thousands = (
        (".", ",") if locale == "en" else (",", "." if locale == "de" else " ")
    )
    sign = "-" if text.startswith("-") else ""
    text = text.lstrip("+-")
    pieces = text.split(decimal)
    if len(pieces) > 2 or (len(pieces) == 2 and not pieces[1].isdigit()):
        flags.append("number_unresolved")
        return result
    integer = pieces[0]
    grouping = " " if " " in integer else thousands
    groups = integer.split(grouping)
    if len(groups) > 1 and (
        not 1 <= len(groups[0]) <= 3 or any(len(x) != 3 for x in groups[1:])
    ):
        flags.append("number_unresolved")
        return result
    integer = "".join(groups)
    if not integer.isdigit():
        flags.append("number_unresolved")
        return result
    value = (
        sign
        + (integer.lstrip("0") or "0")
        + ("." + pieces[1] if len(pieces) == 2 else "")
    )
    result.update(
        value_num=value,
        value_kind="percent" if hint and hint[0] == "%" else "number",
        missing_reason=None,
        publisher_status=status,
    )
    if Decimal(value) == 0 and family:
        flags.append("rounded_to_zero")
    return result


def scaled(value, scale):
    with localcontext() as context:
        context.prec = max(64, len(value) + len(scale) + 4)
        return format(Decimal(value) * Decimal(scale), "f")


def column_has_context(texts, locale):
    decimal = "." if locale.startswith("en") else ","
    return any(
        re.search(r"\d" + re.escape(decimal) + r"\d{1,2}(?:\D|$)", nfc(t))
        for t in texts
    )
