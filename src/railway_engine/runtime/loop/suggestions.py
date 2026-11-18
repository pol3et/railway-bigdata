"""Missing-view candidates over typed plans and checked cells, never question text."""
from copy import deepcopy
from decimal import Decimal
import json

from railway_engine.ask.arithmetic import _preview_sources, inputs_for
from railway_engine.ask.catalogue import ReferenceData
from railway_engine.catalogue.lookup import CatalogueLookup
from railway_engine.contracts.display_labels import UNIT_LABELS
from railway_engine.rules.answer import answer_policy

ORIGIN = 'answer-offer'


def checked_label(template, frozen):
    if '{metric}' not in template:
        return template
    lookup = CatalogueLookup(frozen.snapshot)
    return template.format(metric=lookup.cat.metrics[frozen.pipeline.sources[0]['metric_id']]['label'])


def preview(pipeline, snapshot):
    if snapshot is None:
        return None
    lookup = CatalogueLookup(snapshot)
    return _preview_sources(pipeline.ask, pipeline.sources, lookup.cat, ReferenceData.from_lookup(lookup))


def visible_cells(pipeline, snapshot):
    data = preview(pipeline, snapshot)
    if data is None:
        return None
    native, references, _, steps = data
    selected = []
    for output in pipeline.outputs:
        selected.extend((native if output.get('source') is None else [native[output['source']]])
            if output['show']=='series' else [steps[output['step']]])
    selected.extend(references)
    return { (source.metric_id, source.definition_id,
              json.dumps({key:value for key,value in row['values'].items()
                  if key not in row['cells']},sort_keys=True),
              column['name'], column['unit_code'], json.dumps(row['cells'][column['name']], sort_keys=True))
        for source in selected for row in source.table for column in source.columns
        if column['data_type']=='decimal' and column['name'] in row['cells'] }


def suggestions(pipeline, snapshot=None, context=None):
    ask = pipeline.ask
    policy = answer_policy()
    steps = deepcopy(ask['steps'])
    shown_sources = {index for output in ask['outputs'] if output['show']=='series'
        for index in (range(len(pipeline.sources)) if output.get('source') is None else [output['source']])}
    native_shown = shown_sources == set(range(len(pipeline.sources)))
    if (len(pipeline.sources)==1 and pipeline.sources[0]['period_from']==pipeline.sources[0]['period_to']
            and steps and all(s['op']=='select_point' for s in steps)):
        native_shown = True
    last = steps[-1]['op'] if steps else None
    filters = [i for i,s in enumerate(steps) if s['op']=='filter' and s['field']=='value']
    facts = dict(limited_ranking=last=='top_n' and any(s['op']=='rank' for s in steps),
        threshold_filter=bool(filters), ranking_missing=len(pipeline.sources)==1 and not filters
            and (not steps or last in ('select_point','change.pct','change.diff','cagr')),
        native_missing=not native_shown, simple_native=len(pipeline.sources)==1 and not steps)
    def trust(*ids):
        if context is not None:
            held = context['trusted_context'].setdefault(ORIGIN, [])
            held.extend(ident for ident in ids if ident not in held)
    for rule in policy['suggestions']:
        if not facts[rule['when']]:
            continue
        action = rule['action']
        if action == 'full_ranking':
            prior = steps[-1].get('input')
            index = prior['index'] if prior and prior['kind']=='step' else len(steps)-2
            if steps[index]['op'] != 'rank':
                continue
            yield rule['label'], dict(steps=steps[:-1], outputs=[dict(show='step',step=index)])
        elif action == 'adjacent_threshold':
            data = preview(pipeline, snapshot)
            if data is None or len(filters)!=1 or context is None:
                continue
            index = filters[0]; step = steps[index]
            if step['cmp'] not in ('gt','gte','lt','lte') or len(step['values'])!=1:
                continue
            native, references, _, outputs = data
            source = inputs_for(step, native, outputs[:index], references, outputs[index-1] if index else native[0])[0]
            threshold = Decimal(step['values'][0])
            values = [Decimal(row['cells'][source.value_field]['value']) for row in source.table
                if row['cells'][source.value_field]['value'] is not None
                and 'partial' not in row['cells'][source.value_field]['cell_flags']]
            lower = step['cmp'] in ('gt','gte')
            excluded = [v for v in values if v < threshold] if lower else [v for v in values if v > threshold]
            if not excluded:
                continue
            value = format(max(excluded) if lower else min(excluded), 'f')
            cmp = 'gte' if lower else 'lte'
            updated = deepcopy(steps)
            updated[index].update(cmp=cmp, values=[value], origin={'context': ORIGIN})
            trust(value)
            unit = next(c['unit_code'] for c in source.columns if c['name']==source.value_field)
            yield rule['label'].format(comparison=policy['comparisons'][cmp], value=value,
                unit=UNIT_LABELS.get(unit,unit)), dict(steps=updated)
        elif action == 'rank':
            ranked = deepcopy(steps) or [dict(op='select_point',period=pipeline.sources[0]['period_to'])]
            ranked.append(dict(op='rank',order='desc'))
            patch = dict(steps=ranked, outputs=[dict(show='step',step=len(ranked)-1)])
            label = rule['label']
            if len(pipeline.geos)==1:
                trust('all_reporting')
                patch.update(geos=[], geo_set={'id':'all_reporting','from':{'context':ORIGIN}}, references=[])
                label = rule['wider_label']
            yield label, patch
        elif action == 'native':
            yield rule['label'], dict(steps=[], outputs=[dict(show='series')])
        elif action == 'related_measure' and snapshot is not None and context is not None:
            metric = policy['related_metrics'].get(pipeline.sources[0]['metric_id'])
            if metric is None:
                continue
            trust(metric)
            measure = deepcopy(ask['measures'][0])
            measure.update(metric=metric, **{'from':{'context':ORIGIN}})
            # The parent snapshot is metric-scoped. Resolve the label only
            # after the candidate's own catalogue and observations are checked.
            yield rule['label'], dict(
                measures=[measure], steps=[], outputs=[dict(show='series')])
