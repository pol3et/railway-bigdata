"""Host-only subject binding shared by E0 and statistics follow-ups.

Only user words, accepted catalogue identities and checked saved query references
can supply slots. Titles, captions, conversation prose and model output cannot.
"""
from dataclasses import dataclass

from railway_engine.runtime.routing.statistics import MissingScope, ScopeError, resolve_request, subject_terms
from .ports import TurnFailure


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
            query = source.get('query_ref', {})
            if query.get('tool') != 'stats_query':
                continue
            args = query['arguments']
            if args.get('rollup_to') or args.get('dim1') or args.get('dim2') or args.get('other_publishers', 'none') != 'none':
                continue
            metadata = await ports.saved_query(context, source)
            binding = metadata['binding']
            for geo in args['geo']:
                if geos is not None and geo not in geos:
                    continue
                subjects.append(Subject(args['metric_id'], geo, binding['binding_id'], args['frequency'],
                    binding.get('publisher_id'), binding.get('unit'), args.get('period_from'), args.get('period_to'),
                    dict(widget_id=widget_id, version=spec['version'], render_hash=packet['render_hash'],
                         handle=source['handle'], manifest=metadata.get('manifest'), selected_periods=selected_periods)))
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
    from railway_engine.runtime.routing.explain import explanation_terms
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


async def statistics_request(ports, request, context, question, catalogue):
    try:
        return resolve_request(question, candidates=catalogue), None
    except MissingScope:
        found, *_ = subject_terms(question, catalogue)
        saved = await saved_subjects(ports, request, context)
        subject = one([s for s in saved if compatible(s, found)])
        if subject is None and found['code']:
            subject = one([s for s in saved if compatible(s, found, country=False)])
        if subject is None:
            subject = one(saved)
        if subject is None:
            raise
        fallback = subject.fallback()
        if found['metric'] and subject.metric_id not in found['metric']:
            fallback.update(publisher_id=None, frequency=None)
        slots = resolve_request(question, candidates=catalogue, fallback=fallback)
        same_definition = (slots.metric_id == subject.metric_id and slots.frequency == subject.frequency
                           and slots.publisher_id == subject.publisher_id)
        return slots, subject.binding_id if same_definition else None


def understood(subject, catalogue):
    names = [t['term'] for t in catalogue['terms'] if t['target_kind'] == 'code'
             and t['target_key'] == subject.geo and t.get('language', 'en') == 'en'
             and t['term'] != subject.geo]
    country = min(names, key=len) if names else subject.geo
    metric = next((m['label'] for m in catalogue['metrics'] if m['metric_key'] == subject.metric_id), subject.metric_id)
    return f"I can identify {country}'s {metric.lower()} series, but this version cannot yet explain changes from documents or news."
