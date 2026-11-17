"""Conservative trusted request grammar, independent of model/source messages.

Every token must be an accepted alias, a date, or part of the bounded grammar.
Unknown modifiers refuse rather than silently narrowing the question.
"""
from dataclasses import dataclass
import re
import unicodedata


class ScopeError(ValueError):
    def __init__(self, code, message="Rephrase with one measure, explicit countries and one native period range."):
        self.code = code
        super().__init__(message)


class MissingScope(ScopeError):
    """Missing request slots are questions, not statements about coverage."""

    def __init__(self, field):
        self.field = field
        super().__init__('REQUEST_SCOPE_UNRESOLVED', f'Which {field} should I use?')


@dataclass(frozen=True)
class RequestSlots:
    metric_id: str
    geos: tuple[str, ...]
    period_from: str | None
    period_to: str | None
    frequency: str | None
    publisher_id: str | None
    recipe: str
    assumptions: tuple[str, ...]
    question: str


def candidate_projection(catalogue):
    fields = {
        "metrics": ("id", "metric_key", "label", "status"),
        "terms": ("term", "language", "target_kind", "target_key", "is_default", "status"),
        "bindings": ("id", "binding_key", "metric_id", "publisher_id", "publisher_label", "frequency", "status"),
    }
    return {kind: [{key: row[key] for key in keys if key in row}
                   for row in catalogue.get(kind, ()) if row.get("status") == "accepted"]
            for kind, keys in fields.items()}


def _tokens(text):
    return re.findall(r"\w+|%", unicodedata.normalize("NFKC", text).casefold().replace("kilometres", "kilometers"))


def subject_terms(question: str, candidates: dict):
    """Accepted aliases in user words only; no date/intent interpretation."""
    candidates = candidate_projection(candidates)
    normalized = unicodedata.normalize("NFKC", question)
    # Preserve original case for ISO tokens; lowercase 'at' is never Austria.
    raw_tokens = list(re.finditer(r"\w+|%", normalized))
    raw = [token[0] for token in raw_tokens]
    words = _tokens(normalized)
    if len(words) > 500:
        raise ScopeError("REQUEST_SCOPE_TOO_LARGE")
    if set(words) & {"not", "except", "excluding", "without", "nicht", "ohne", "außer", "instead", "rather"}:
        raise ScopeError('REQUEST_SCOPE_AMBIGUOUS', "Negated or alternative scope needs an explicit positive rephrasing.")
    aliases = []
    metrics = {m["metric_key"] for m in candidates["metrics"]}
    for t in candidates["terms"]:
        if t["target_kind"] in ("metric", "code"):
            if t["target_kind"] == "code" and t["term"].upper() == t["target_key"]:
                # ISO codes are handled below with their original case intact.
                continue
            aliases.append((_tokens(t["term"]), t["target_kind"], t["target_key"], t.get("is_default", False)))
    if "rail.passenger_km" in metrics and any(t["term"] == "passenger traffic" for t in candidates["terms"]):
        for term in ("rail passenger transport", "passenger transport", "passenger traffic", "passenger kilometres", "passenger kilometers", "passenger km", "pkm"):
            aliases.append((_tokens(term), "metric", "rail.passenger_km", "transport" in term or "traffic" in term))
    for b in candidates["bindings"]:
        if b.get("publisher_label"):
            aliases.append((_tokens(b["publisher_label"]), "publisher", b["publisher_id"], False))
    aliases.sort(key=lambda a: -len(a[0]))
    found = {"metric": set(), "code": set(), "publisher": set()}
    defaults, used, explicit_metrics = set(), set(), set()
    codes = {t["target_key"] for t in candidates["terms"] if t["target_kind"] == "code"}
    i = 0
    while i < len(words):
        matches = [a for a in aliases if words[i:i + len(a[0])] == a[0]]
        if matches:
            length = len(matches[0][0])
            for tokens, kind, target, default in matches:
                if len(tokens) != length:
                    break
                found[kind].add(target)
                if kind == "metric" and default:
                    defaults.add(target)
                if kind == "metric" and " ".join(tokens) not in ("passenger traffic", "rail passenger transport", "passenger transport", "personenverkehr"):
                    explicit_metrics.add(target)
            used.update(range(i, i + length))
            i += length
        elif raw[i] in codes:
            found["code"].add(raw[i]); used.add(i); i += 1
        else:
            i += 1
    if len(found["code"]) > 40:
        raise ScopeError("REQUEST_SCOPE_TOO_LARGE")
    if explicit_metrics == {"rail.passengers"}:
        found["metric"] = explicit_metrics
    return found, defaults, used, raw_tokens, words


def resolve_request(question: str, *, candidates: dict, fallback=None) -> RequestSlots:
    unresolved = "REQUEST_SCOPE_UNRESOLVED"
    ambiguous = "REQUEST_SCOPE_AMBIGUOUS"
    if not isinstance(question, str) or not question.strip():
        raise ScopeError(unresolved)
    normalized = unicodedata.normalize("NFKC", question)
    found, defaults, used, raw_tokens, words = subject_terms(question, candidates)
    raw = [token[0] for token in raw_tokens]
    inherited = False
    if fallback:
        for kind, key in (('metric', 'metric_id'), ('code', 'geo'), ('publisher', 'publisher_id')):
            if not found[kind] and fallback.get(key):
                found[kind].add(fallback[key])
                inherited = True
    if len(found["metric"]) > 1 or len(found["publisher"]) > 1:
        raise ScopeError(ambiguous)
    if len(found["metric"]) != 1:
        raise MissingScope('measure')
    if not found["code"]:
        raise MissingScope('country')
    if "all" in words or ("total" in words and len(found["code"]) > 1):
        raise ScopeError(unresolved, "A computed group total or membership expansion is unavailable; request explicit native series.")
    frequencies = set()
    for i, word in enumerate(words):
        if word in ("annual", "annually", "yearly", "jährlich", "jährliche", "jährlichen"):
            frequencies.add("A"); used.add(i)
        if word in ("quarterly", "vierteljährlich", "quartalsweise"):
            frequencies.add("Q"); used.add(i)
    date_matches = list(re.finditer(r"(?<!\w)(\d{4}(?:[-–—]Q\d+)?)(?!\w)", normalized, re.I))
    dates = [re.sub("[–—]", "-", m[1].upper()) for m in date_matches]
    if not dates and inherited and fallback.get('period_from') and fallback.get('period_to'):
        dates = [fallback['period_from'], fallback['period_to']]
        if dates[0] == dates[1]:
            dates.pop()
    if len(dates) not in (0, 1, 2):
        raise ScopeError(ambiguous)
    lookup = len(dates) == 1
    comparison_words = set("compare comparison compared change changes difference differenz absolute percent percentage prozentuale prozent gap versus vs vergleich vergleiche änderung entwicklung".split()) | {"%"}
    if lookup and (len(found["code"]) != 1 or set(words) & comparison_words):
        raise ScopeError(unresolved, "A native lookup needs one country and one period without a comparison.")
    if lookup:
        dates.append(dates[0])
    for i, token in enumerate(raw_tokens):
        if any(match.start() <= token.start() and token.end() <= match.end()
               for match in date_matches):
            used.add(i)
    if dates and any("Q" in d for d in dates):
        frequencies.add("Q")
    if len(frequencies) > 1:
        raise ScopeError(ambiguous)
    frequency = next(iter(frequencies), fallback.get('frequency') if fallback else None)
    if dates:
        from railway_engine.catalogue.service import periods, CatalogueError
        if int(dates[1][:4]) - int(dates[0][:4]) >= 100:
            raise ScopeError("REQUEST_SCOPE_TOO_LARGE")
        try:
            periods(frequency or "A", *dates)
        except CatalogueError as exc:
            raise ScopeError(unresolved) from exc
        if dates[0] > dates[1] or (dates[0] == dates[1] and not lookup):
            raise ScopeError(unresolved)
    percent = any(w in ("percent", "percentage", "prozentuale", "prozent", "%") for w in words)
    difference = any(w in ("difference", "differenz", "absolute") for w in words)
    if percent and difference:
        raise ScopeError(ambiguous)
    grammar = set("compare comparison show please rail railway in for and of the from to between both series visual gap each country s change changes transport versus vs with by over during years year chart draw plot a an as per according published total all native data vergleich vergleiche zeige für und von bis zwischen beide reihen im den die der das änderung entwicklung difference differenz absolute percent percentage prozentuale prozent".split()) | {"%"}
    grammar.update(("how", "did", "compared"))
    if fallback:
        grammar.update(('it', 'this', 'that'))
    if not date_matches:
        grammar.update(("has", "changed", "time", "history", "trend"))
    if lookup:
        grammar.update("what is was value wie hoch war ist wert".split())
    unknown = [raw[i] for i, word in enumerate(words) if i not in used and word not in grammar]
    if unknown:
        raise ScopeError(unresolved, "Unsupported measure, country or qualifier: " + ", ".join(unknown)[:200] + ".")
    metric = next(iter(found["metric"]))
    assumptions = ("Passenger transport uses the accepted passenger-kilometre reading.",) if metric in defaults and metric == "rail.passenger_km" else ()
    return RequestSlots(metric, tuple(sorted(found["code"])), dates[0] if dates else None,
        dates[1] if dates else None, frequency, next(iter(found["publisher"]), None),
        "lookup" if lookup else "percent_change" if percent else "difference", assumptions, question)
