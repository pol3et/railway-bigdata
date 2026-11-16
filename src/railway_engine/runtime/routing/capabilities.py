"""Host-owned capabilities from accepted definitions and published native cells."""
import re
from collections import defaultdict
from railway_engine.catalogue import Catalogue, CatalogueError
from .statistics import resolve_request, ScopeError


def is_capability_question(question):
    text = ' '.join(re.findall(r'\w+', question.casefold()))
    return bool(re.fullmatch(
        r'(?:please )?(?:help(?: me)?|(?:show|list) (?:your )?(?:capabilities|available data|datasets)|'
        r'what can (?:i|we|you) (?:research|ask|do|compare)(?: here| then)?|'
        r'what (?:data|datasets|measures|countries|sources) (?:do you have|are available|are loaded))', text))


def describe(snapshot):
    cat = Catalogue(snapshot)
    measures, examples = [], []
    by_series = defaultdict(list)
    for row in snapshot['observations']:
        if row['has_value'] and 'partial' not in row.get('cell_flags', []):
            by_series[row['series_id']].append(row['period_key'])
    # A binding is advertised only when it has published numeric observations.
    for binding in sorted(cat.bindings.values(), key=lambda b: b['binding_key']):
        metric = cat._metric(binding['metric_id'])
        countries = {}
        for series in cat._series(binding):
            axis = sorted(set(by_series[series['id']]))
            if axis:
                countries[series['dimensions'][binding['dimension_map']['geo']]] = {
                    'from': axis[0], 'to': axis[-1], 'periods': axis}
        if not countries:
            continue
        sem = cat.semantics[binding['semantics_id']]
        measures.append(dict(metric=metric['metric_key'], label=metric['label'], definition=metric['definition'],
            unit=sem['unit_code'], scale_to_base=sem['scale_to_base'], frequency=binding['frequency'],
            source=binding['publisher_label'], countries=countries))
    # Validate complete questions through exactly the grammar and preference policy
    # used for chat. Missing cells, ambiguous aliases and unbound geos produce no chip.
    from railway_engine.runtime.loop.statistics_scope import bind_scope
    example_groups = []
    for measure in measures:
        candidates = []
        aliases = sorted({t['term'] for t in cat.terms if t['target_kind'] == 'metric'
                          and t['target_key'] == measure['metric'] and t.get('language') == 'en'}, key=lambda s: (-len(s), s))
        for geo, span in sorted(measure['countries'].items()):
            for alias in aliases:
                question = f"{alias} in {geo} in {span['to']}"
                try:
                    slots = resolve_request(question, candidates=snapshot)
                    scope = bind_scope(slots, manifest={'catalogue': snapshot}, manifest_handle='capabilities')
                    if scope.metric_id != measure['metric']:
                        continue
                    coverage = cat.coverage(scope.binding_id, [geo], scope.period_from, scope.period_to)
                    if coverage['cells_observed'] != 1 or coverage['gap_count']:
                        continue
                    chosen = cat._binding(scope.binding_id)
                    selected_series = [s for s in cat._series(chosen) if s['dimensions'][chosen['dimension_map']['geo']] == geo]
                    if len(selected_series) != 1 or scope.period_from not in by_series[selected_series[0]['id']]:
                        continue
                except (ScopeError, CatalogueError):
                    continue
                if question not in candidates:
                    candidates.append(question)
                break
            if len(candidates) == 5:
                break
        measure['examples'] = candidates
        measure['terms'] = [t['term'] for t in cat.terms if t['target_kind'] == 'metric' and t['target_key'] == measure['metric']]
        example_groups.append(candidates)
    for index in range(5):
        for group in example_groups:
            if index < len(group) and group[index] not in examples:
                examples.append(group[index])
            if len(examples) == 5:
                break
        if len(examples) == 5:
            break
    return dict(measures=measures, examples=examples)


def answer(coverage):
    cards = []
    for measure in coverage['measures']:
        spans = '; '.join(f"{geo}: {span['from']}–{span['to']}" for geo, span in sorted(measure['countries'].items()))
        detail = (f"{measure['definition']} Unit: {measure['unit']} (scale to base: {measure['scale_to_base']}). "
                  f"Source: {measure['source']}. Native frequency: {measure['frequency']}. "
                  f"Observed spans (may contain gaps): {spans}")
        cards.append(dict(scope=measure['label'], state='covered', detail=detail[:2000], fetch_candidates=[]))
    return dict(status='completed', reason=None, answer_type='coverage', claims=[], verdicts=[], coverage=cards[:100],
        widget_refs=[], limitations=(['Available: native country lookups and period comparisons. Numeric answers use checked tool results.']
        if cards else ['No accepted published statistics are loaded yet.']) + ['Try: '+q for q in coverage['examples']],
        question=None, next_actions=[])


def refusal(reason, coverage, question=""):
    from railway_engine.catalogue.service import _contains
    desired_frequency = 'Q' if re.search(r'quarter|\d{4}-Q[1-4]', question, re.I) else 'A'
    def rank(measure):
        matches = [len(term.split()) for term in measure['terms'] if _contains(question, term)]
        return (max(matches, default=0), measure['frequency'] == desired_frequency)
    candidates = [m for m in coverage['measures'] if m['examples']]
    if not candidates:
        return reason + ' No answerable native examples are currently available.'
    closest = max(candidates, key=rank)
    spans = '; '.join(f"{geo}: {span['from']}–{span['to']}" for geo, span in list(sorted(closest['countries'].items()))[:3])
    return (reason + f" Available: {closest['label']} ({closest['unit']}), native {closest['frequency']}; {spans}."
            + ' Try: ' + closest['examples'][0] + '. Ask “What can I research?” for all loaded measures, countries, periods and sources.')
