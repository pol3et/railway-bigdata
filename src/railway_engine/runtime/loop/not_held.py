"""Checked scope and alternatives for a model-declared unavailable measure.

The model, after reviewing every accepted measure, owns the semantic nonmatch.
The host verifies identities, exact request spans, catalogue freshness and cells;
it never interprets a question using words, regexes or similarity thresholds.
"""
from copy import deepcopy
from uuid import NAMESPACE_URL, uuid5

from railway_engine.ask.compile import CompileError
from railway_engine.catalogue.lookup import CatalogueLookup
from railway_engine.catalogue.service import normalize
from railway_engine.contracts.display_labels import GEO_LABELS
from .ports import TurnFailure


class UnheldGeography(TurnFailure):
    """The measure review passed, but no country can authorize a web offer."""
    def __init__(self, measure):
        self.measure = measure
        super().__init__('INVALID_MODEL_OUTPUT', 'The named place needs an unambiguous catalogue identity.')


def check_missing_measure(args, catalogue, question):
    lookup = CatalogueLookup(catalogue.catalogue, require_pinned=True)
    ids = sorted(lookup.cat.metrics)
    if (sorted(args['reviewed_metric_ids']) != ids
            or args['heard'] not in question or args['geo_heard'] not in question
            or not args['heard'].strip() or not args['measure'].strip()
            or any(c.isdigit() or c in '\r\n' for c in args['measure'])):
        raise TurnFailure('INVALID_MODEL_OUTPUT', 'The missing measure needs a grounded scope and complete catalogue review.')
    names = {normalize(v) for m in lookup.cat.metrics.values() for v in (m['metric_key'], m['label'])}
    names.update(normalize(t['term']) for t in lookup.cat.terms if t['target_kind']=='metric')
    if normalize(args['heard']) in names or normalize(args['measure']) in names:
        raise TurnFailure('INVALID_MODEL_OUTPUT', 'A held measure cannot be reported as absent.')
    matches = [c['id'] for c in lookup.catalogue_search(args['geo_heard'], 'geo')
               if c['evidence']['match'] in ('exact_name','exact_alias','exact_code')]
    if matches != [args['geo']]:
        raise UnheldGeography(args['measure'])
    return dict(version='statistics-gap-admission/2', kind='unheld_measure',
        measure=args['measure'], heard=args['heard'], geo=args['geo'], geo_heard=args['geo_heard'],
        wants_explanation=args['wants_explanation'],
        metric_versions=sorted(m['id'] for m in lookup.cat.metrics.values()))


async def alternatives(ports, ctx, missing, compile_context, policy):
    """One native proposal per accepted definition; all periods come from cells."""
    catalogue = await ports.planning_context(ctx)
    lookup = CatalogueLookup(catalogue.catalogue, require_pinned=True)
    cc = deepcopy(compile_context)
    origin = {'context':'not-held-catalogue'}
    trusted = cc['trusted_context'].setdefault('not-held-catalogue', [])
    trusted.extend([missing['geo'], 'full_range'])
    candidates, coverage, seen = [], [], set()
    for binding in sorted(lookup.cat.bindings.values(), key=lambda b:(b['frequency']!='A', b['binding_key'])):
        metric = lookup.cat._metric(binding['metric_id'])
        signature = (metric['metric_key'], binding['publisher_id'], binding['frequency'])
        if signature in seen or binding['frequency'] not in ('A','Q'):
            continue
        seen.add(signature)
        trusted.extend(signature)
        value = dict(schema='ask/2', skill='statistics', measures=[{'metric':signature[0], 'from':origin}],
            geos=[{'id':missing['geo'], 'from':origin}], geo_set=None, highlight=[], references=[],
            period={'anchor':'full_range','origin':origin}, frequency={'value':signature[2], 'origin':origin},
            publisher={'id':signature[1], 'from':origin}, steps=[], outputs=[{'show':'series'}],
            missing='keep_gaps', assumptions=[], not_applied=[])
        try:
            frozen = await ports.preview_statistics(ctx, value, **cc, skill=policy)
        except CompileError:
            continue
        if not frozen.pipeline.coverage['observed']:
            continue
        source = frozen.pipeline.sources[0]
        cat = CatalogueLookup(frozen.snapshot).cat
        bound = cat._binding(source['binding_id'])
        series_ids = {s['id'] for s in cat._series(bound)
                      if s['dimensions'][bound['dimension_map']['geo']]==missing['geo']}
        observed = sorted(o['period_key'] for o in frozen.snapshot['observations']
                          if o['series_id'] in series_ids and o['has_value'] and o.get('value_num') is not None
                          and 'partial' not in o.get('cell_flags',[]))
        if not observed:
            continue
        # Pin the checked span into the offered Ask. Clicking explicitly chooses
        # that span; it is no longer an inferred full-range assumption.
        trusted.append(observed[0]+'/'+observed[-1])
        value['period'] = {'from':observed[0], 'to':observed[-1], 'origin':origin}
        frozen = await ports.preview_statistics(ctx, value, **cc, skill=policy)
        source = frozen.pipeline.sources[0]
        place = GEO_LABELS.get(missing['geo'], missing['geo'])
        span = source['period_from']+'–'+source['period_to']
        frequency = {'A':'annual', 'Q':'quarterly'}[source['frequency']]
        label = f"Show {metric['label']} for {place} ({frequency}, {span})"
        coverage.append(dict(scope=metric['label'], state='covered', fetch_candidates=[],
            detail=f"{place}: {frequency}, {span}; {binding['publisher_label']}. Held span may contain gaps."))
        candidates.append(dict(id='held-'+str(len(candidates)), label=label, frozen=frozen))
        if len(candidates)==2:
            break
    return candidates, coverage, cc


def coverage_answer(missing, held):
    place = GEO_LABELS.get(missing['geo'], missing['geo'])
    note = f"{missing['measure']} for {place} is not held in the current data."
    notes = [note]
    if missing['wants_explanation']:
        notes.append('Held statistics cannot establish causes. Explanations need checked documents or web sources; no cause is asserted.')
    return dict(status='partial', reason=None, answer_type='coverage', claims=[], verdicts=[],
        coverage=[dict(scope=missing['measure'], state='not_covered', detail=note, fetch_candidates=[]), *held],
        widget_refs=[], limitations=notes, question=None, next_actions=[], unheld_measure=deepcopy(missing))


def attach_search(db, ctx, answer, missing):
    """Use M41 admission and the existing consent service; never run discovery."""
    from contextlib import nullcontext
    from psycopg.types.json import Jsonb
    from railway_engine.tools.web.offers import statistics_gap_payload
    result = deepcopy(answer)
    ident = str(uuid5(NAMESPACE_URL, 'unheld-measure-web:'+ctx['agent_run_id']))
    place = GEO_LABELS.get(missing['geo'], missing['geo'])
    label = f"Search the web for {missing['measure']} in {place}"
    if missing['wants_explanation']:
        label += ' and explanations'
    result['next_actions'].append(dict(kind='search_web', label=label, ref=ident))
    try:
        payload = statistics_gap_payload(ctx, result, missing, ident)
        with db.transaction() if hasattr(db,'transaction') else nullcontext():
            saved = db.execute('SELECT conv.web_offer_put(%s,%s)', (Jsonb(ctx), Jsonb(payload))).fetchone()[0]
        if saved and saved['offer_id']==ident:
            return result
    except Exception:
        pass  # Optional discovery rolls back to its savepoint, retaining coverage.
    result = deepcopy(answer)
    result['limitations'].append('Web discovery is currently unavailable. The checked coverage is retained.')
    return result


async def publish(ports, request, ctx, missing, compile_context, *, policy, turn):
    from .chips import caller, publish_reading, stored_call
    from .questions import question_offers
    candidates, held, cc = await alternatives(ports, ctx, missing, compile_context, policy)
    answer = coverage_answer(missing, held)
    if candidates:
        anchor, choices = question_offers(candidates)
        # Do not present an unexecuted alternative as the interpretation of the
        # original request. Only durable, explicitly labelled choices escape.
        _, events = await publish_reading(ports, request, ctx, anchor, choices, cc, turn=turn,
            question='Choose a held series instead, or search for the missing measure.',
            answer=answer, not_held=missing, alternatives_only=True)
        return events
    def save():
        from railway_engine.api.stream.ask_store import AskStore
        from railway_engine.api.stream.display import resolve_display
        store = AskStore(ports.api)
        with store.transaction(caller(request, ctx, turn)):
            data = attach_search(ports.api, ctx, answer, missing)
            event = turn.event('data-answer', data, 'a:'+ctx['agent_run_id'])
            display = resolve_display(data, lambda handle: None)  # No numeric/quotation claims.
            store.sql('stream_append', ctx, event, display)
            return [event]
    return await stored_call(ports, turn, save)
