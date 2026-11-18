"""Host-owned capabilities from accepted definitions and published native cells."""
import re
from collections import defaultdict
from railway_engine.catalogue import Catalogue, CatalogueError
from railway_engine.ask.compile import compile_ask, CompileError
from railway_engine.skills.capabilities.legacy import refusal



def describe_measures(snapshot):
    cat = Catalogue(snapshot)
    measures = []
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
    return measures


def describe(snapshot):
    cat = Catalogue(snapshot)
    measures, examples = describe_measures(snapshot), []
    # Capability-answer suggestions remain separate from the curated start page.
    example_groups = []
    for measure in measures:
        candidates = []
        aliases = sorted({t['term'] for t in cat.terms if t['target_kind'] == 'metric'
                          and t['target_key'] == measure['metric'] and t.get('language') == 'en'}, key=lambda s: (-len(s), s))
        for geo, span in sorted(measure['countries'].items()):
            for alias in aliases:
                question = f"{alias} in {geo} in {span['to']}"
                try:
                    origin={'context':'capability.recipe'}
                    ask=dict(schema='ask/2',skill='statistics',measures=[{'metric':measure['metric'],'from':origin}],
                        geos=[{'id':geo,'from':origin}],geo_set=None,highlight=[],
                        period={'from':span['to'],'to':span['to'],'origin':{'heard':span['to']}},
                        frequency={'value':measure['frequency'],'origin':origin},publisher=None,steps=[],
                        outputs=[{'show':'series'}],missing='keep_gaps',not_applied=[],assumptions=[])
                    plan=compile_ask(ask,snapshot,question=question,
                        trusted_context={'capability.recipe':[geo,measure['metric'],measure['frequency']]},_options=False)
                    if plan.coverage['observed']!=1 or plan.coverage['missing']:
                        continue
                except (CompileError,CatalogueError):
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
