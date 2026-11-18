"""Persist E2 numbers and multi-source quotes using the existing validators."""
import asyncio
from decimal import Decimal

from railway_engine.contracts.display_labels import GEO_LABELS, UNIT_LABELS
from railway_engine.widgets.presets.summary import format_number
from railway_engine.runtime.loop.explanation_checks import checked_quote, relevant_attribution, search_plan
from railway_engine.skills.explain_change.legacy import Subject


def resolve_explanation_display(answer, resolve, quote, reads, attribution):
    from .display import resolve_display
    numeric = [c for c in answer['claims'] if c['value_refs']]
    quoted = [c for c in answer['claims'] if c['quote_refs']]
    if len(numeric)+len(quoted) != len(answer['claims']): raise ValueError('Unbound explanation claim')
    display = resolve_display(dict(answer, answer_type='comparison', claims=numeric), resolve)
    if numeric:
        format_change(display, numeric, resolve)
    if not quoted: return display
    if len(numeric) < 3: raise ValueError('A quotation requires a checked exact change')
    first = numeric[0]['value_refs'][0]
    source = resolve(first['handle'])
    args = source['render_tables']['query_ref']['arguments']
    binding = source['render_tables']['binding']
    subject = Subject(args['metric_id'], args['geo'][0], binding['binding_id'], args['frequency'],
                      binding.get('publisher_id'), binding['unit'])
    baseline, target = [next(r['values']['period'] for r in source['data']
                            if r['row_id'] == claim['value_refs'][0]['row_id']) for claim in numeric[:2]]
    from railway_engine.runtime.loop.explanation_checks import exact_change
    endpoints = exact_change(source, subject, baseline, target)
    if endpoints is None: raise ValueError('Missing explanation endpoints')
    delta = Decimal(endpoints[1]['values']['value'])-Decimal(endpoints[0]['values']['value'])
    direction = 'fall' if delta < 0 else 'rise' if delta > 0 else 'unchanged'
    _, terms = search_plan(subject, baseline, target)
    for claim in quoted:
        prefix, handle = claim['id'].split(':', 1)
        if prefix not in ('e2-quote', 'e2-support') or handle not in reads:
            raise ValueError('Unbound E2 quotation')
        window = reads[handle]
        checked = asyncio.run(checked_quote(window, handle, quote))
        if dict(claim, id=checked['id']) != checked: raise ValueError('Changed E2 quote')
        kind = relevant_attribution(window, subject, target, direction, terms)
        if prefix == 'e2-support' and kind != 'attributed explanation': raise ValueError('Unlinked explanation')
        label = kind if prefix == 'e2-support' or kind == 'operator context' else 'context'
        meta = attribution(handle, window['passage_id'])
        date = ('publication period starts '+meta['publication_date']) if meta.get('publication_date') else 'publication date unknown'
        period = target if kind == 'attributed explanation' else 'not established from this passage'
        intro = f"{meta['publisher']} — {date}; source event period {period}; requested change {baseline}→{target}; {label}: “"
        display['claims'].append(dict(claim_id=claim['id'], segments=[dict(kind='text', text=intro),
            dict(kind='quote', text=checked['text'], ref=checked['quote_refs'][0], evidence_ids=checked['evidence_ids']),
            dict(kind='text', text='”')]))
    return display


def format_change(display, numeric, resolve):
    """Turn already-validated E2 fragments into one sentence, keeping every chip."""
    if len(numeric) not in (2, 3, 4):
        raise ValueError('Unexpected explanation values')
    chips = [claim['segments'][1] for claim in display['claims']]
    first_ref, last_ref = (claim['value_refs'][0] for claim in numeric[:2])
    source = resolve(first_ref['handle'])
    if first_ref['handle'] != last_ref['handle'] or first_ref['column'] != 'value' or last_ref['column'] != 'value':
        raise ValueError('Explanation endpoints differ')
    rows = [next(r for r in source['data'] if r['row_id'] == ref['row_id']) for ref in (first_ref, last_ref)]
    if rows[0]['values']['geo'] != rows[1]['values']['geo']:
        raise ValueError('Explanation countries differ')
    start, end = (row['values']['period'] for row in rows)
    if start >= end: raise ValueError('Explanation periods are not ordered')
    delta = Decimal(chips[1]['cell']['value']) - Decimal(chips[0]['cell']['value'])
    verb = 'fell' if delta < 0 else 'rose' if delta > 0 else 'stayed unchanged'
    country = GEO_LABELS.get(rows[0]['values']['geo'], rows[0]['values']['geo'])
    unit = UNIT_LABELS.get(source['render_tables']['binding']['unit'], source['render_tables']['binding']['unit'])
    label = source['render_tables']['label'].lower()
    for i, chip in enumerate(chips):
        if i >= 2:
            calc = chip['calculation']['arguments']
            if (calc['handle'] != source['handle'] or calc['from_period'] != start or calc['to_period'] != end
                    or calc['recipe'] != ('difference' if i == 2 else 'percent_change')):
                raise ValueError('Explanation calculation differs from endpoints')
        chip['text'] = format_number(chip['cell']['value'], signed=i >= 2, percent=i == 3)
    def text(value): return dict(kind='text', text=value)
    display['claims'][0]['segments'] = [text(f"{country}'s {label} {verb} from "), chips[0], text(f' {unit} in {start} to ')]
    display['claims'][1]['segments'] = [chips[1], text(f' in {end}' + (': ' if len(chips) > 2 else '. Change unavailable.'))]
    if len(chips) > 2:
        display['claims'][2]['segments'] = [chips[2], text(f' {unit} (' + ('' if len(chips) == 4 else 'percentage unavailable).'))]
    if len(chips) == 4:
        chips[3]['text'] += '%'
        display['claims'][3]['segments'] = [chips[3], text(').')]
    # Retain publisher caveats that were part of each checked endpoint template.
    caveats = list(dict.fromkeys(claim['text'].split(' Publisher', 1)[1] for claim in numeric[:2] if ' Publisher' in claim['text']))
    display['claims'][-1]['segments'].extend(text(' Publisher' + caveat) for caveat in caveats)
