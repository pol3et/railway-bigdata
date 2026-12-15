"""Bounded narration over checked facts. No source prose or measured model text.

Exact sentence forms are a presentation invariant, not an intent classifier.
Rejecting every non-template text span also rejects number words, directions,
swapped subjects and unsupported assertions in any language.
"""
import asyncio
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path

from railway_engine.ask.compile import digest
from railway_engine.calculations.contracts import validator
from railway_engine.contracts.display_labels import GEO_LABELS, UNIT_LABELS
from railway_engine.runtime.routing.checks import claim_template
from .measures import measure, period_text, subject, display_value
from .statistics_subject import subject as row_subject


def summary_tool():
    schema = json.loads((Path(__file__).resolve().parents[4] / 'contracts/tools/summary_draft.model.schema.json').read_text())
    for key in ('$id', '$schema', 'title', 'x-version'):
        schema.pop(key, None)
    return dict(name='summary_draft', description='Select checked facts and copy a supported sentence form. Never write quantities.',
                parameters=schema, strict=True)


def summary_schema_sha256():
    return digest(summary_tool())


def form_segments(form, *, legacy=False):
    def text(value): return dict(kind='text', text=value, ref=None)
    def ref(name): return dict(kind='value_ref', text=None, ref=name)
    if form == 'point':
        parts = [ref('subject'), text(': ' if legacy else ': the value of '), ref('metric'), text(' in ' if legacy else ' '), ref('period'),
                 text(' was '), ref('value'), text(' '), ref('unit'), text('.')]
    elif form == 'value_first':
        parts = [text('For '), ref('subject'), text(', ' if legacy else ', the value of '), ref('metric'), text(' was '),
                 ref('value'), text(' '), ref('unit'), text(' in ' if legacy else ' '), ref('period'), text('.')]
    elif form == 'rank':
        parts = [ref('subject'),text(' ranks '),ref('value'),text(' of '),ref('population'),
                 text(' by '),ref('metric'),text(' '),ref('period'),text('.')]
    else:
        raise ValueError('Unsupported summary form')
    return parts + [ref('qualification'), dict(kind='citation_ref', text=None, ref='evidence')]


def summary_facts(answer, results, *, legacy=False, require_endpoint_pair=False):
    sources = {r['handle']: r for r in results}
    facts = {}
    for claim in answer['claims']:
        if len(claim['value_refs']) != 1 or claim['quote_refs']:
            continue
        ref = claim['value_refs'][0]
        result = sources[ref['handle']]
        row = next(r for r in result['data'] if r['row_id'] == ref['row_id'])
        field = ref['column']; cell = row['cells'][field]
        template = claim_template(result, row, field, ref['ref'])
        if (claim['text'] != template.replace('{'+ref['ref']+'}', cell['value'])
                or set(claim['evidence_ids']) != set(row['evidence_ids'])):
            raise ValueError('Unchecked summary fact')
        unit = next(c['unit_code'] for c in result['columns'] if c['name'] == field)
        description = measure(result, field)
        label = ({'difference': 'change in ', 'percent_change': 'percentage change in ',
                 'rank': 'rank of ', 'indexed': 'index of '}.get(field, '') + result['render_tables']['label']) if legacy else description['label']
        note = {'observed': '', 'provisional': ' Publisher status: provisional.',
                'estimated_publisher': ' Publisher status: estimated by publisher.'}[cell['value_status']]
        if 'break' in cell['cell_flags']: note += ' Publisher marks a break in series.'
        caveats=result['render_tables']['source_metadata'].get('caveats', [])
        if caveats: note += ' '+' '.join(caveats)
        facts[claim['id']] = dict(id=claim['id'], relation=claim['relation'], ref=deepcopy(ref),
            evidence_ids=deepcopy(row['evidence_ids']), cell=deepcopy(cell), unit_code=unit,
            values=dict(subject=row_subject(result,row,display=True) if legacy else subject(row['values']), metric=label,
                period=(row['values'].get('extreme_periods') or row['values']['period']) if legacy else period_text(description,row['values'].get('extreme_periods') or row['values']['period']),
                value=format(Decimal(cell['value']), ',f') if legacy else display_value(cell['value'], decimals=description.get('decimals', 1)),
                unit=UNIT_LABELS.get(unit, unit) or '', qualification=note))
        if field=='rank' and result['render_tables'].get('rank_context') and not legacy:
            from .measures import ordinal_suffix
            ranked = measure(result)
            facts[claim['id']]['form'] = 'rank'
            facts[claim['id']]['values'].update(metric=ranked['label'],
                value=display_value(cell['value'],decimals=0)+ordinal_suffix(cell['value']),
                population=str(result['render_tables']['rank_context']['population']))
    endpoint_pairs = {}
    for fact in facts.values():
        result = sources[fact['ref']['handle']]
        calc = result['render_tables'].get('calculation') or {}
        field = fact['ref']['column']
        if field not in ('difference', 'percent_change') or calc.get('operation') not in ('change.diff','change.pct','summary'):
            continue
        params = calc.get('parameters', {})
        operands = calc.get('operands', [])
        if not operands or not params.get('from') or not params.get('to'): continue
        binding = operands[0].get('binding_version_id')
        if not binding: continue
        key = (fact['values']['subject'], binding, params['from'], params['to'])
        endpoint_pairs.setdefault(key, {}).setdefault(field, []).append(fact)
    if require_endpoint_pair and len(endpoint_pairs)==1:
        pair = next(iter(endpoint_pairs.values()))
        if all(len(pair.get(field, ()))==1 for field in ('difference','percent_change')):
            for field in ('difference','percent_change'):
                pair[field][0]['required_comparison'] = True
    for result in results:
        context = result['render_tables'].get('answer_context')
        if not context or result['kind']!='stats_query' or len({r['values']['period'] for r in result['data']})!=1:
            continue
        country_rows = {r['row_id'] for r in result['data'] if r['values']['geo'] in context['country_geos']}
        candidates = [f for f in facts.values() if f['ref']['handle']==result['handle']
            and f['ref']['column']=='value' and f['ref']['row_id'] in country_rows]
        if len({f['values']['subject'] for f in candidates})<2:
            continue
        # Claims are capped; an omitted row still belongs to the displayed
        # table. Never name the largest value of only the retained claims.
        observed = [Decimal(r['cells']['value']['value']) for r in result['data']
            if r['row_id'] in country_rows and r['cells'].get('value',{}).get('value') is not None]
        low, high = min(observed), max(observed)
        if low == high:
            continue
        for direction, value in [('largest',high),('smallest',low)]:
            matches = [f for f in candidates if Decimal(f['cell']['value'])==value]
            if not matches:
                continue
            for fact in matches:
                fact['values']['qualification'] += context[('tied_' if observed.count(value)>1 else '')+direction]
            matches[0]['required_comparison'] = True
    return facts


def default_draft(facts):
    # Prefer the latest checked output for each subject, with derived facts
    # already ordered first by the checked answer projection. No new arithmetic.
    selected = []
    for fact in sorted(facts.values(), key=lambda f: (not f.get('required_comparison',False),f.get('form')!='rank')):
        same = None if fact.get('required_comparison') else next((i for i, f in enumerate(selected) if
            (f['values']['subject'],f['values']['metric']) ==
            (fact['values']['subject'],fact['values']['metric'])), None)
        if same is None:
            if len(selected) < 3: selected.append(fact)
        elif (not selected[same].get('required_comparison') and selected[same]['relation'] == fact['relation']
                and selected[same]['values']['period'] < fact['values']['period']):
            selected[same] = fact
    return dict(version='summary-draft/1', sentences=[dict(fact_id=f['id'], form=f.get('form','point'),
        segments=form_segments(f.get('form','point'))) for f in selected])


def resolve_summary(draft, facts, *, legacy=False):
    try:
        validator('tools/summary_draft.model.schema.json').validate(draft)
    except Exception as exc:
        raise ValueError('Invalid summary structure') from exc
    sentences, seen = [], set()
    if facts and not draft['sentences']:
        raise ValueError('A checked answer requires a summary fact')
    required = [f['id'] for f in facts.values() if f.get('required_comparison')][:3]
    if not set(required) <= {s['fact_id'] for s in draft['sentences']}:
        raise ValueError('The summary must retain the checked comparison extremes')
    for sentence in draft['sentences']:
        ident = sentence['fact_id']
        if ident not in facts or ident in seen or sentence['segments'] != form_segments(sentence['form'], legacy=legacy):
            raise ValueError('Unsupported summary text or fact reference')
        seen.add(ident); fact = facts[ident]; segments = []
        if (sentence['form']=='rank') != (fact.get('form')=='rank'):
            raise ValueError('Rank facts require the rank sentence form')
        for segment in sentence['segments']:
            if segment['kind'] == 'text':
                segments.append(dict(kind='text', text=segment['text']))
            elif segment['kind'] == 'value_ref':
                segments.append(dict(kind='value_ref', text=fact['values'][segment['ref']], field=segment['ref'],
                    ref=deepcopy(fact['ref']), evidence_ids=deepcopy(fact['evidence_ids'])))
            else:
                segments.append(dict(kind='citation_ref', evidence_ids=deepcopy(fact['evidence_ids'])))
        sentences.append(dict(fact_id=ident, segments=segments))
    return sentences


def narration_candidates(facts, limit=12):
    """Bound the optional narrator, not the persisted checked answer/table."""
    preferred = [sent['fact_id'] for sent in default_draft(facts)['sentences']]
    required = [f['id'] for f in facts.values() if f.get('required_comparison')][:3]
    ids = list(dict.fromkeys([*required, *preferred, *facts]))
    return {ident: facts[ident] for ident in ids[:limit]}


def model_input(facts):
    # Only typed fact identities/descriptions and reference names. Periods,
    # quantities, units and directions are exclusively resolved on the host.
    return dict(facts=[dict(id=f['id'], relation=f['relation'], form=f.get('form','point'), subject=f['values']['subject'], metric=f['values']['metric'], subject_ref='subject', metric_ref='metric',
        period_ref='period', value_ref='value', unit_ref='unit', qualification_ref='qualification',
        citation_ref='evidence') for f in facts.values()],
        forms={form: form_segments(form) for form in ('point', 'value_first','rank')})


async def summarize(ports, context, answer, results, *, turn, chip=False):
    facts = summary_facts(answer, results, require_endpoint_pair=True)
    draft = default_draft(facts); source = 'fallback'
    fits = turn.model_fits('final') if not chip and facts else False
    if not chip and facts and not fits:
        answer['limitations'].append('Time was reserved to return the checked results; the summary uses checked facts without model narration.')
    if not chip and facts and len(turn.models) < turn.model_limit and fits:
        try:
            candidates = narration_candidates(facts)
            reply = await ports.complete([
                dict(role='system', content='Select up to three checked facts. Copy a supplied sentence form exactly. '
                     'Use reference segments for all factual content, quantities, periods, units and relations. '
                     'Return summary_draft only; never add prose.'),
                dict(role='user', content=json.dumps(model_input(candidates), ensure_ascii=False))],
                [summary_tool()], context, 0, phase='final', tool_choice='summary_draft')
            from railway_engine.models.gateway import validate_tool_result
            if reply.get('tool_calls'):
                raise ValueError('One summary tool call required')
            validate_tool_result(reply, [summary_tool()], 'summary_draft', None)
            proposed = reply['tool_call']['arguments']
            resolve_summary(proposed, candidates)
            draft, source = proposed, 'model'
        except asyncio.CancelledError:
            raise
        except Exception:
            # A valid checked result remains useful after a narrator outage.
            if turn.cancel.is_set():
                turn.check()
    return dict(version='statistics-summary/2', source=source, draft=deepcopy(draft), sentences=resolve_summary(draft, facts))


def qualification_facts():
    return {'checked-fact': dict(id='checked-fact', relation='observed', ref={}, evidence_ids=[],
        values=dict(subject='Checked subject', metric='Checked measure', period='period', value='value', unit='unit', qualification=''))}


def qualification_draft():
    return default_draft(qualification_facts())
