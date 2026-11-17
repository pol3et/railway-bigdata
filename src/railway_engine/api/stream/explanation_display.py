"""Persist E2 numbers and multi-source quotes using the existing validators."""
import asyncio
from decimal import Decimal

from railway_engine.runtime.loop.explanation_checks import checked_quote, relevant_attribution, search_plan
from railway_engine.runtime.loop.subject import Subject


def resolve_explanation_display(answer, resolve, quote, reads, attribution):
    from .display import resolve_display
    numeric = [c for c in answer['claims'] if c['value_refs']]
    quoted = [c for c in answer['claims'] if c['quote_refs']]
    if len(numeric)+len(quoted) != len(answer['claims']): raise ValueError('Unbound explanation claim')
    display = resolve_display(dict(answer, answer_type='comparison', claims=numeric), resolve)
    if not quoted: return display
    if len(numeric) < 3: raise ValueError('A quotation requires a checked exact change')
    first = numeric[0]['value_refs'][0]
    source = resolve(first['handle'])
    args = source['render_tables']['query_ref']['arguments']
    binding = source['render_tables']['binding']
    subject = Subject(args['metric_id'], args['geo'][0], binding['binding_id'], args['frequency'],
                      binding.get('publisher_id'), binding['unit'])
    baseline, target = args['period_from'], args['period_to']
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
