"""Minimal explanation-only compatibility; deleted by PR A4.

Statistics never imports this module. Only causal subject binding, native
scope verification and the explanation final-answer schema remain here.
"""
import re
import unicodedata
from dataclasses import dataclass, asdict
from decimal import Decimal
from railway_engine.catalogue import Catalogue, CatalogueError
from railway_engine.catalogue.service import periods
from railway_engine.statistics.types import MissingScope, ScopeError, StatisticsReadSpec
from railway_engine.runtime.loop.ports import TurnFailure
from copy import deepcopy
_CHANGE = re.compile(
    r'\b(?:fall|fell|fallen|rise|rose|risen|drop|dropped|decline|declined|increase|increased|'
    r'decrease|decreased|change|changed|changes|growth|grew|'
    r'sank|sinken|fiel|fallen|stieg|steigen|rückgang|anstieg|änderung|verändert|'
    r'csökkent|csökkenés|nőtt|növekedés|változott|változás)\b', re.I)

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


# Reviewed surface forms from the design examples, mapped to catalogue aliases.
# This is deliberately finite: unknown entities/qualifiers require clarification.
_SUBJECT_FORMS = {
    'austrian': 'Austria', 'hungarian': 'Hungary', 'österreichs': 'Österreich',
    'ungarns': 'Ungarn', 'gütermenge': 'Güterverkehr', 'schienengüterverkehr': 'Güterverkehr',
    'ausztriában': 'Ausztria', 'magyarországon': 'Magyarország',
}
_LINK_WORDS = set('''why what did does do caused causes explains our reports attribute
    the this that these series chart curve it its in of for from to between and rail railway
    s so drastically sharply much strongly change changes please
    warum wodurch erklärt sich welche ursachen gründe nennen unsere berichte gibt es
    für der die das den dem dieser diese dieses reihe kurve im in von bis zwischen und so stark
    miért az a ez sor ben ban en évben annual annually yearly quarterly
    jährlich jährliche jährlichen vierteljährlich quartalsweise éves negyedéves'''.split())


def explanation_terms(text, catalogue):
    text = unicodedata.normalize('NFKC', text)
    text = re.sub(r'\w+', lambda m: _SUBJECT_FORMS.get(m[0].casefold(), m[0]), text)
    found, _, used, _, words = subject_terms(text, catalogue)
    unknown = [word for i, word in enumerate(words) if i not in used and word not in _LINK_WORDS
               and not _CHANGE.fullmatch(word) and not re.fullmatch(r'\d{4}|q[1-4]', word)]
    frequencies = set()
    if set(words) & {'annual', 'annually', 'yearly', 'jährlich', 'jährliche', 'jährlichen', 'éves'}:
        frequencies.add('A')
    if set(words) & {'quarterly', 'vierteljährlich', 'quartalsweise', 'negyedéves'}:
        frequencies.add('Q')
    return found, frequencies, unknown
class SubjectChoice(ScopeError):
    def __init__(self, message='Which series should I use? Select one series or name its country and measure.'):
        super().__init__('REQUEST_SCOPE_AMBIGUOUS', message)


@dataclass(frozen=True)
class Subject:
    metric_id: str
    geo: str
    binding_id: str
    frequency: str
    publisher_id: str | None
    unit: str | None
    period_from: str | None = None
    period_to: str | None = None
    series_ref: dict | None = None

    def fallback(self):
        return {key: getattr(self, key) for key in (
            'metric_id', 'geo', 'frequency', 'publisher_id', 'period_from', 'period_to')}


async def saved_subjects(ports, request, context):
    selected = request['selection']
    ids = await ports.report_widgets(context, request['report_id'])
    if any(pin['widget_id'] not in ids for pin in selected):
        raise TurnFailure('SCOPE_MISMATCH', 'Select a saved widget from this report.')
    pins = {pin['widget_id']: pin for pin in selected}
    if len(pins) != len(selected):
        raise SubjectChoice()
    subjects = []
    for widget_id in pins or ids:
        ports.check()
        full = await ports.widget(context, widget_id, None)
        if not full.get('ok'):
            raise TurnFailure('STALE_VERSION', 'Select the current saved widget before continuing.')
        spec, packet = full['spec'], full['presentation']
        pin = pins.get(widget_id)
        rows = packet['render_tables']['main']
        selected_periods = []
        if pin:
            if (spec['version'] != pin['version'] or packet['render_hash'] != pin['render_hash']
                    or not set(pin['row_ids']) <= {row['row_id'] for row in rows}):
                raise TurnFailure('STALE_VERSION', 'The selected widget changed. Select its current version before continuing.')
            if pin['kind'] not in ('widget', 'series', 'point', 'range', 'row', 'cell'):
                raise SubjectChoice('Which statistics series should I use? Select a saved chart or name its country and measure.')
            if pin['row_ids']:
                rows = [row for row in rows if row['row_id'] in pin['row_ids']]
            # Keys are only useful after checking them against the current rows.
            if pin['keys']:
                rows = [row for row in rows if all(str(row['values'].get(k)) == v for k, v in pin['keys'].items())]
                if not rows:
                    raise TurnFailure('STALE_VERSION', 'The selected series keys are unavailable in the current widget.')
            if pin.get('range'):
                span = pin['range']
                periods = {str(row['values'].get('period')) for row in rows}
                if span['field'] != 'period' or span['from'] not in periods or span['to'] not in periods or span['from'] >= span['to']:
                    raise SubjectChoice('Select an exact period range from the saved series.')
                selected_periods = [span['from'], span['to']]
            elif pin['kind'] in ('point', 'row', 'cell') and (pin['row_ids'] or pin['keys']):
                selected_periods = sorted({str(row['values']['period']) for row in rows if row['values'].get('period')})
        geos = {row['values'].get('geo') for row in rows} if pin and (pin['row_ids'] or pin['keys']) else None
        for source in spec['sources']:
            metadata = await ports.saved_query(context, source)
            native_sources=metadata.get('native_sources',[source|metadata])
            for native in native_sources:
                query = native.get('query_ref', {})
                if query.get('tool') != 'stats_query':
                    continue
                args = query['arguments']
                if args.get('rollup_to') or args.get('dim1') or args.get('dim2') or args.get('other_publishers', 'none') != 'none':
                    continue
                binding = native['binding']
                for geo in args['geo']:
                    if geos is not None and geo not in geos:
                        continue
                    subjects.append(Subject(args['metric_id'], geo, binding['binding_id'], args['frequency'],
                        binding.get('publisher_id'), binding.get('unit'), args.get('period_from'), args.get('period_to'),
                        dict(widget_id=widget_id, version=spec['version'], render_hash=packet['render_hash'],
                             handle=native['handle'], manifest=native.get('manifest'), selected_periods=selected_periods)))
    return subjects


def compatible(subject, found, *, country=True):
    return (not found['metric'] or subject.metric_id in found['metric']) and (
        not country or not found['code'] or subject.geo in found['code']) and (
        not found['publisher'] or subject.publisher_id in found['publisher'])


def one(subjects):
    # Identical views of the same pinned result are one subject; different saved
    # results/definitions are deliberately ambiguous even if their labels match.
    unique = {(s.metric_id, s.geo, s.binding_id, s.frequency,
               s.series_ref['handle'] if s.series_ref else None): s for s in subjects}
    if len(unique) > 1:
        raise SubjectChoice()
    return next(iter(unique.values()), None)


def native_subject(found, catalogue, fallback=None, frequency=None):
    metric = next(iter(found['metric']), fallback.metric_id if fallback else None)
    geo = next(iter(found['code']), fallback.geo if fallback else None)
    if not metric:
        raise MissingScope('measure')
    if not geo:
        raise MissingScope('country')
    metrics = {m['id']: m['metric_key'] for m in catalogue['metrics'] if m['status'] == 'accepted'}
    bindings = [b for b in catalogue['bindings'] if b['status'] == 'accepted'
                and metrics.get(b['metric_id'], b['metric_id']) == metric
                and (not found['publisher'] or b['publisher_id'] in found['publisher'])
                and (frequency is None or b['frequency'] == frequency)
                and (fallback is None or fallback.metric_id != metric
                     or (found['publisher'] and fallback.publisher_id not in found['publisher'])
                     or (frequency is not None and frequency != fallback.frequency)
                     or b['binding_key'] == fallback.binding_id)]
    if len(bindings) != 1:
        raise SubjectChoice('Which native series should I use? Name its country, measure and publisher or select a saved series.')
    binding = bindings[0]
    semantics = next((s for s in catalogue.get('semantics', []) if s['id'] == binding.get('semantics_id')), {})
    return Subject(metric, geo, binding['binding_key'], binding['frequency'], binding.get('publisher_id'),
                   binding.get('unit_code') or semantics.get('unit_code'))


async def explanation_subject(ports, request, context, question, catalogue):
    found, frequencies, unknown = explanation_terms(question, catalogue)
    # Validate supplied selections even if explicit words would otherwise suffice.
    saved = await saved_subjects(ports, request, context)
    if unknown or len(frequencies) > 1 or any(len(found[k]) > 1 for k in ('metric', 'code', 'publisher')):
        raise SubjectChoice('Which country and measure should I use? Name one native series or select it and rephrase the change question.')
    frequency = next(iter(frequencies), None)
    matched = one([s for s in saved if compatible(s, found) and (frequency is None or s.frequency == frequency)])
    if matched:
        return matched
    # An explicitly different country may inherit the measure/native definition,
    # but must not acquire the old country's frozen handle.
    compatible_saved = [s for s in saved if compatible(s, found, country=False)]
    if found['metric'] and found['code']:
        fallback = one(compatible_saved) if len(compatible_saved) == 1 else None
    else:
        fallback = one(compatible_saved or saved)
    return native_subject(found, catalogue, fallback, frequency)


def understood(subject, catalogue):
    names = [t['term'] for t in catalogue['terms'] if t['target_kind'] == 'code'
             and t['target_key'] == subject.geo and t.get('language', 'en') == 'en'
             and t['term'] != subject.geo]
    country = min(names, key=len) if names else subject.geo
    metric = next((m['label'] for m in catalogue['metrics'] if m['metric_key'] == subject.metric_id), subject.metric_id)
    return f"I can identify {country}'s {metric.lower()} series, but this version cannot yet explain changes from documents or news."


@dataclass(frozen=True)
class ExplanationScope(StatisticsReadSpec):
    metric_version_id: str
    binding_id: str
    binding_version_id: str
    unit_code: str
    comparability_class: str
    manifest_handle: str
    full_published_range: bool = False


def mismatch(message="Executed scope differs from the trusted request scope."):
    raise ScopeError("REQUEST_SCOPE_MISMATCH", message)


def bind_explanation_scope(slots: StatisticsReadSpec, *, manifest: dict, manifest_handle: str, binding_id=None) -> ExplanationScope:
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
        return ExplanationScope(**(asdict(slots) | dict(period_from=first, period_to=last, frequency=frequency,
            publisher_id=chosen["publisher_id"], assumptions=tuple(assumptions))), metric_version_id=metric["id"],
            binding_id=chosen["binding_id"], binding_version_id=chosen["binding_version_id"], unit_code=chosen["unit"],
            comparability_class=chosen["comparability_class"], manifest_handle=manifest_handle, full_published_range=full_range)
    except CatalogueError as exc:
        code = "REQUEST_SCOPE_AMBIGUOUS" if exc.code.startswith("AMBIGUOUS") else "REQUEST_SCOPE_UNRESOLVED"
        raise ScopeError(code, "No single accepted native scope matches; rephrase with a supported measure, countries and periods.") from exc


def check_source(scope, source):
    extra = source["render_tables"]
    if source["kind"] != "stats_query" or extra.get("manifest_handle") != scope.manifest_handle:
        mismatch()
    a=extra['query_ref']['arguments']
    if (a['metric_id'] not in (scope.metric_id,scope.metric_version_id)
            or len(a['geo'])!=len(scope.geos) or set(a['geo'])!=set(scope.geos)
            or a['frequency']!=scope.frequency or a['period_from']!=scope.period_from or a['period_to']!=scope.period_to
            or a['binding_id'] not in (None,scope.binding_id,scope.binding_version_id)
            or a['rollup_to'] is not None or a['other_publishers']!='none' or a['as_of'] is not None
            or a['dim1'] is not None or a['dim2'] is not None or a['values1'] or a['values2']
            or a['group_by'] not in ([],['geo'])):
        mismatch()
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


def fixed_answer_schema(value):
    """The final tool may copy checked facts, never introduce new prose/refs."""
    if isinstance(value,dict):
        return dict(type='object',properties={k:fixed_answer_schema(v) for k,v in value.items()},
            required=list(value),additionalProperties=False)
    if isinstance(value,list):
        items={'anyOf':[fixed_answer_schema(v) for v in value]} if value else {'type':'string'}
        return dict(type='array',items=items,minItems=len(value),maxItems=len(value))
    if value is None:return {'type':'null'}
    return dict(type='boolean' if type(value) is bool else 'integer' if type(value) is int else 'string',enum=[value])
