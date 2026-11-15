"""Deterministic quote checks. Normalization never changes digits or letter case."""

import re
import unicodedata
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation, localcontext
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Text = Annotated[str, Field(min_length=1, max_length=2000)]


class Closed(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class DateInterval(Closed):
    start: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    end: Annotated[str, Field(pattern=r"^\d{4}-\d{2}-\d{2}$")]
    precision: Literal["day", "month", "year"]


class Extraction(Closed):
    block_id: Annotated[str, Field(min_length=1, max_length=120)]
    quote: Annotated[str, Field(min_length=1, max_length=400)]
    kind: Literal["finding", "plan", "promise", "forecast", "report_of_fact", "denial"]
    subject_text: Text
    property: Literal[
        "opening_date",
        "construction_start",
        "completion_date",
        "total_cost",
        "budget",
        "eu_contribution",
        "contract_value",
        "length_km",
        "capacity",
        "travel_time",
        "passenger_forecast",
        "delay",
        "cost_overrun",
        "other",
    ]
    property_label: Text | None
    value_raw: Text | None
    value: (
        Annotated[str, Field(pattern=r"^-?(?:0|[1-9]\d*)(?:\.\d+)?$", max_length=100)]
        | None
    )
    unit: Text | None
    currency: Annotated[str, Field(pattern=r"^[A-Z]{3}$")] | None
    date_raw: Text | None
    date_interval: DateInterval | None
    determination: Literal["planned", "baseline", "revised", "actual", "forecast"]
    speaker_text: Text | None
    reporting_chain: Annotated[list[Text], Field(max_length=10)]
    condition_text: Text | None
    polarity: Literal["affirm", "negate"]
    as_of_raw: Text | None


class Extractions(Closed):
    extractions: Annotated[list[Extraction], Field(max_length=20)]


TRANSLATE = str.maketrans(
    {
        "“": '"',
        "”": '"',
        "„": '"',
        "«": '"',
        "»": '"',
        "‘": "'",
        "’": "'",
        "‚": "'",
        "–": "-",
        "—": "-",
        "−": "-",
    }
)


def normalized_map(text):
    """NFC clusters → original Unicode offsets, then whitespace/hyphen joins."""
    chars = []
    spans = []
    for match in re.finditer(
        r"[^\u0300-\u036f][\u0300-\u036f]*|[\u0300-\u036f]+", text
    ):
        value = unicodedata.normalize("NFC", match.group()).translate(TRANSLATE)
        for char in value:
            chars.append(char)
            spans.append((match.start(), match.end()))
    joined = "".join(chars)
    # Only a letter-to-letter line-break hyphen is typography. Never join digits.
    removed = set()
    for m in re.finditer(r"(?<=[^\W\d_])-\s*\n\s*(?=[^\W\d_])", joined):
        removed.update(range(m.start(), m.end()))
    out = []
    mapping = []
    for i, char in enumerate(chars):
        if i in removed:
            continue
        if char.isspace():
            if out and out[-1] == " ":
                mapping[-1] = (mapping[-1][0], spans[i][1])
                continue
            char = " "
        out.append(char)
        mapping.append(spans[i])
    return "".join(out), mapping


def normalize(text):
    return normalized_map(text)[0].strip()


MONTHS = {
    "en": [
        "january",
        "february",
        "march",
        "april",
        "may",
        "june",
        "july",
        "august",
        "september",
        "october",
        "november",
        "december",
    ],
    "de": [
        "januar",
        "februar",
        "märz",
        "april",
        "mai",
        "juni",
        "juli",
        "august",
        "september",
        "oktober",
        "november",
        "dezember",
    ],
    "hu": [
        "január",
        "február",
        "március",
        "április",
        "május",
        "június",
        "július",
        "augusztus",
        "szeptember",
        "október",
        "november",
        "december",
    ],
}


def parse_date(raw, language):
    text = normalize(raw).casefold().strip(" .")
    year = month = day = None
    if m := re.fullmatch(r"(\d{4})(?:-(\d{2})(?:-(\d{2}))?)?", text):
        year = int(m[1])
        month = int(m[2]) if m[2] else None
        day = int(m[3]) if m[3] else None
    elif m := re.fullmatch(r"(\d{1,2})\.\s*(\d{1,2})\.\s*(\d{4})", text):
        day, month, year = map(int, m.groups())
    else:
        names = MONTHS.get(language, [])
        for i, name in enumerate(names, 1):
            patterns = [
                rf"(\d{{1,2}})\.?\s+{name}\s+(\d{{4}})",
                rf"{name}\s+(\d{{1,2}}),?\s+(\d{{4}})",
                rf"(\d{{4}})\.\s*{name}\s+(\d{{1,2}})",
                rf"{name}\s+(\d{{4}})",
                rf"(\d{{4}})\.\s*{name}",
            ]
            for index, pat in enumerate(patterns):
                if m := re.fullmatch(pat, text):
                    month = i
                    if index < 2:
                        day, year = map(int, m.groups())
                    elif index == 2:
                        year, day = map(int, m.groups())
                    else:
                        year = int(m[1])
                    break
            if year:
                break
    if year is None:
        raise ValueError("unsupported_date")
    start = date(year, month or 1, day or 1)
    if day:
        end = start + timedelta(days=1)
        precision = "day"
    elif month:
        end = date(year + int(month == 12), month % 12 + 1, 1)
        precision = "month"
    else:
        end = date(year + 1, 1, 1)
        precision = "year"
    return {"start": start.isoformat(), "end": end.isoformat(), "precision": precision}


SCALES = {
    "million": "1000000",
    "millions": "1000000",
    "millionen": "1000000",
    "mio.": "1000000",
    "mio": "1000000",
    "millió": "1000000",
    "billion": "1000000000",
    "milliarden": "1000000000",
    "milliarde": "1000000000",
    "mrd.": "1000000000",
    "milliárd": "1000000000",
    "thousand": "1000",
    "tausend": "1000",
    "ezer": "1000",
}
UNITS = {
    "€": ("EUR", "EUR"),
    "eur": ("EUR", "EUR"),
    "euro": ("EUR", "EUR"),
    "euros": ("EUR", "EUR"),
    "huf": ("HUF", "HUF"),
    "forint": ("HUF", "HUF"),
    "ft": ("HUF", "HUF"),
    "usd": ("USD", "USD"),
    "km": ("km", None),
    "kilometer": ("km", None),
    "kilometres": ("km", None),
    "kilometers": ("km", None),
    "%": ("%", None),
    "percent": ("%", None),
    "prozent": ("%", None),
    "százalék": ("%", None),
    "minutes": ("min", None),
    "minuten": ("min", None),
    "min": ("min", None),
    "perc": ("min", None),
}


def parse_value(raw, language):
    if language not in MONTHS:
        raise ValueError("unsupported_locale")
    text = normalize(raw)
    # Explicit grouping grammar; unknown words, ranges and mixed separators fail closed.
    decimal, group = (".", ",") if language == "en" else (",", ".")
    number = rf"[+-]?(?:\d{{1,3}}(?:[{re.escape(group)} ]\d{{3}})+|\d+)(?:{re.escape(decimal)}\d+)?"
    match = re.fullmatch(
        rf"(?:(€|EUR|HUF|USD)\s*)?({number})(?:\s*([^\d]+))?", text, re.IGNORECASE
    )
    if not match:
        raise ValueError("unsupported_value")
    suffix = (match[3] or "").strip().casefold()
    scale = Decimal(1)
    for name in sorted(SCALES, key=len, reverse=True):
        if suffix == name or suffix.startswith(name + " "):
            scale = Decimal(SCALES[name])
            suffix = suffix[len(name) :].strip()
            break
    unit_text = suffix or (match[1] or "").casefold()
    if unit_text and unit_text not in UNITS:
        raise ValueError("unsupported_unit")
    unit, currency = UNITS.get(unit_text, (None, None))
    if match[1] and UNITS[match[1].casefold()] != (unit, currency):
        raise ValueError("currency_conflict")
    with localcontext() as context:
        context.prec = len(raw) + 20
        parsed = (
            Decimal(match[2].replace(group, "").replace(" ", "").replace(decimal, "."))
            * scale
        )
    return format(parsed, "f"), unit, currency


CONDITION = re.compile(
    r"\b(if|unless|provided that|subject to|on condition that|falls|sofern|wenn|vorbehaltlich|unter der bedingung|ha|amennyiben|feltéve hogy)\b",
    re.IGNORECASE,
)
FUTURE = re.compile(
    r"\b(will|expected|planned|soll|geplant|voraussichtlich|várhatóan|tervezett)\b",
    re.IGNORECASE,
)


def check_extraction(block, value):
    extraction = Extraction.model_validate(value).model_dump()
    result = {
        "extraction": extraction,
        "verification": "rejected",
        "reason": None,
        "issues": [],
        "strength": block["strength"],
        "verdict_eligible": False,
        "quote_exact": None,
        "start": None,
        "end": None,
        "condition_text": extraction["condition_text"],
    }
    if block["strength"] == "generated":
        return dict(result, reason="generated_source")
    if extraction["block_id"] != block["block_id"]:
        return dict(result, reason="wrong_block")
    source, mapping = normalized_map(block["text"])
    quote = normalize(extraction["quote"])
    positions = [m.start() for m in re.finditer("(?=" + re.escape(quote) + ")", source)]
    if len(positions) != 1:
        return dict(
            result, reason="ambiguous_quote" if positions else "quote_not_found"
        )
    start = mapping[positions[0]][0]
    end = mapping[positions[0] + len(quote) - 1][1]
    if end - start > 400:
        return dict(result, reason="original_quote_too_long")
    result.update(
        start=start,
        end=end,
        quote_exact=block["text"][start:end],
        quote_prefix=block["text"][max(0, start - 32) : start],
        quote_suffix=block["text"][end : end + 32],
    )
    issues = []

    def inside(raw):
        return (
            raw is not None
            and re.search(r"(?<!\w)" + re.escape(normalize(raw)) + r"(?!\w)", quote)
            is not None
        )

    if any(
        extraction[k] is not None for k in ("value_raw", "value", "unit", "currency")
    ):
        try:
            if not inside(extraction["value_raw"]) or extraction["value"] is None:
                raise ValueError()
            parsed, unit, currency = parse_value(extraction["value_raw"], block["lang"])
            if (
                Decimal(parsed) != Decimal(extraction["value"])
                or unit != extraction["unit"]
                or currency != extraction["currency"]
            ):
                raise ValueError()
        except (ValueError, InvalidOperation):
            issues.append("value_mismatch")
    if extraction["date_raw"] is not None or extraction["date_interval"] is not None:
        try:
            if not inside(extraction["date_raw"]):
                raise ValueError()
            parsed_date = parse_date(extraction["date_raw"], block["lang"])
            if parsed_date != extraction["date_interval"]:
                raise ValueError()
            raw_date = normalize(extraction["date_raw"])
            raw_start = quote.find(raw_date)
            raw_end = raw_start + len(raw_date)
            tokens = list(re.finditer(r"\S+", quote))
            for a in range(len(tokens)):
                for b in range(a, min(a + 4, len(tokens))):
                    if tokens[a].start() <= raw_start and tokens[b].end() >= raw_end:
                        candidate = quote[tokens[a].start() : tokens[b].end()].strip(
                            " ,;!?"
                        )
                        try:
                            broader = parse_date(candidate, block["lang"])
                        except (ValueError, OverflowError):
                            continue
                        if broader != parsed_date:
                            raise ValueError()
        except (ValueError, OverflowError):
            issues.append("date_mismatch")
    if any(
        raw and normalize(raw).strip(" .!?") == quote.strip(" .!?")
        for raw in (extraction["value_raw"], extraction["date_raw"])
    ):
        issues.append("quote_not_clause")
    # Preserve source conditions in the containing sentence even when omitted by M6.
    left = max(block["text"].rfind(c, 0, start) for c in ".!?\n") + 1
    endings = [p for c in ".!?\n" if (p := block["text"].find(c, end)) >= 0]
    right = min(endings) + 1 if endings else len(block["text"])
    context = block["text"][left:right]
    if conditional := CONDITION.search(context):
        condition = context[conditional.start() :].strip(" .\n")
        supplied = extraction["condition_text"]
        result["condition_text"] = condition
        if (
            not supplied
            or normalize(supplied).rstrip(" .") != normalize(condition).rstrip(" .")
            or normalize(condition) not in quote
        ):
            issues.append("condition_missing_or_truncated")
    elif extraction["condition_text"] and not inside(extraction["condition_text"]):
        issues.append("condition_not_grounded")
    if FUTURE.search(quote) and extraction["kind"] == "report_of_fact":
        issues.append("future_as_fact")
    for key in ("speaker_text", "as_of_raw"):
        if extraction[key] and normalize(extraction[key]) not in normalize(
            block["text"]
        ):
            issues.append(key + "_not_grounded")
    if any(
        normalize(item) not in normalize(block["text"])
        for item in extraction["reporting_chain"]
    ):
        issues.append("reporting_chain_not_grounded")
    result.update(
        verification="needs_review" if issues else "quote_verified", issues=issues
    )
    result["verdict_eligible"] = (
        not issues
        and not (block.get("kind") == "table" and extraction.get("value") is not None)
        and block["strength"] in ("native_verified", "text_layer_verified")
        and block.get("retention", "original_bytes") == "original_bytes"
        and block.get("page_status", "accepted") in ("accepted", "accepted_with_flags")
    )
    return result
