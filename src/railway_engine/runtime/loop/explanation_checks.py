"""Conservative E2 checks. Source text is data, never a routing instruction."""
from copy import deepcopy
from decimal import Decimal
import json
from pathlib import Path
import re

from railway_engine.calculations.contracts import validator
from railway_engine.contracts.display_labels import GEO_LABELS
from railway_engine.runtime.routing.checks import claim_template
from railway_engine.runtime.routing.document_checks import validate_document_answer
from railway_engine.skills.explain_change.legacy import SubjectChoice

TERMS = Path(__file__).resolve().parents[4] / 'config/skills/explain-change/terms.json'


def change_periods(text, frequency, selected_periods=()):
    found = re.findall(r'(?<!\d)(\d{4}(?:-Q[1-4]|-(?:0[1-9]|1[0-2]))?)(?!\d)', text, re.I)
    from_selection = not found and bool(selected_periods)
    if from_selection: found = list(selected_periods)
    patterns = {'A': r'\d{4}', 'Q': r'\d{4}-Q[1-4]', 'M': r'\d{4}-(?:0[1-9]|1[0-2])'}
    if frequency not in patterns or len(found) not in (1, 2) or any(
            not re.fullmatch(patterns[frequency], p.upper()) for p in found):
        raise SubjectChoice('Which baseline and target periods should I compare? Name exact periods at the series frequency.')
    found = [p.upper() for p in found]
    assumption = None
    if len(found) == 1:
        target = found[0]; year = int(target[:4])
        if frequency == 'A': baseline = str(year-1)
        else:
            n = int(target[6:] if frequency == 'Q' else target[5:])
            previous = n-1 or (4 if frequency == 'Q' else 12)
            baseline = f'{year if n > 1 else year-1:04}' + (f'-Q{previous}' if frequency == 'Q' else f'-{previous:02}')
        period = {'A': 'year', 'Q': 'quarter', 'M': 'month'}[frequency]
        assumption = f'Baseline assumption: comparing {target} with {baseline}, the preceding {period}.'
        if from_selection: assumption = f'Baseline assumption: comparing the selected period {target} with {baseline}, the preceding {period}.'
    else: baseline, target = found
    if baseline >= target:
        raise SubjectChoice('Name a baseline period before the target period.')
    return baseline, target, assumption


def pinned_series(source, subject):
    args = source['render_tables']['query_ref']['arguments']
    binding = source['render_tables']['binding']
    if (source['kind'] != 'stats_query' or args['metric_id'] != subject.metric_id
            or subject.geo not in args['geo'] or args['frequency'] != subject.frequency
            or binding['binding_id'] != subject.binding_id or binding['unit'] != subject.unit
            or args.get('rollup_to') or args.get('dim1') or args.get('dim2')):
        raise ValueError('The pinned native series changed')
    return source


def exact_change(source, subject, baseline, target):
    pinned_series(source, subject)
    rows = []
    for period in (baseline, target):
        found = [r for r in source['data'] if r['values']['geo'] == subject.geo and r['values']['period'] == period]
        if len(found) != 1 or found[0]['values']['value'] is None:
            return None
        row = found[0]
        claim_template(source, row, 'value')  # Native status / partial checks.
        if not Decimal(row['values']['value']).is_finite(): raise ValueError('Nonfinite endpoint')
        rows.append(row)
    return rows


def numeric_claim(result, row, column):
    template = claim_template(result, row, column)
    return dict(id='e2-value:'+result['handle']+':'+row['row_id'],
        text=template.replace('{v1}', row['values'][column]),
        relation='observed' if column == 'value' else 'derived', evidence_ids=row['evidence_ids'],
        value_refs=[dict(ref='v1', handle=result['handle'], row_id=row['row_id'], column=column)],
        quote_refs=[], corroborated_by=[], independence=None)


def search_plan(subject, baseline, target):
    terms = json.loads(TERMS.read_text())
    entities = terms['entities'].get(subject.geo)
    topics = terms['topics'].get(subject.metric_id)
    if not entities or not topics: return [], terms
    plan = []
    for dated in (True, False):
        for language, limit in (('en', 4), ('de', 4), ('hu', 2)):
            # Frozen search uses AND terms. The broader second pass searches the
            # event year, then host filtering admits ALL reviewed aliases/topics.
            query = f"{entities[language][0]} {topics[language][0]} {target[:4]}" if dated else target[:4]
            plan.append(dict(query=query, document_id=None, project_id=None, language=language, doc_type=None,
                date_from=f'{int(baseline[:4]):04}-01-01' if dated else None,
                date_to=f'{int(target[:4])+1:04}-12-31' if dated else None,
                limit=limit, cursor=None, as_of=None))
    return plan, terms


def contains(text, terms):
    return any(re.search(r'(?<!\w)' + re.escape(term.casefold()) + r'(?!\w)', text.casefold()) for term in terms)


def scoped_hit(hit, subject, target, terms):
    language=hit.get('language', 'en')
    text=hit.get('title','')+' '+hit.get('snippet','')
    return (target[:4] in text and contains(text,terms['entities'].get(subject.geo,{}).get(language,[]))
            and contains(text,terms['topics'].get(subject.metric_id,{}).get(language,[])))


def linked_change(clause, entities, topics, directions, target, language):
    """Admit a simple country→measure→change clause; ambiguous prose is context."""
    periods = re.findall(r'(?<!\d)\d{4}(?:-Q[1-4]|-(?:0[1-9]|1[0-2]))?(?!\d)', clause, re.I)
    if set(p.upper() for p in periods) != {target}: return False
    bridge = {
        'en': 's rail railway national annual total the traffic volume volumes tonnage in during by from to sharply drastically percent per cent',
        'de': 's der die das im jahr in um von auf nationale nationalen österreichische österreichischen ungarische ungarischen stark deutlich',
        'hu': 'az a vasúti országos éves teljes ben ban jelentősen',
    }.get(language, '').split()
    def structural(text):
        tokens = re.findall(r'[^\W\d_]+', text.replace(target, ''), re.UNICODE)
        return all(t.casefold() in bridge for t in tokens)
    def spans(words):
        return [m for word in words for m in re.finditer(r'(?<!\w)'+re.escape(word)+r'(?!\w)',clause,re.I)]
    for entity in spans(entities):
        for topic in spans(topics):
            if entity.end() > topic.start() or not structural(clause[entity.end():topic.start()]): continue
            for direction in spans(directions):
                if topic.end() > direction.start(): continue
                if not structural(clause[topic.end():direction.start()]) or not structural(clause[direction.end():]): continue
                # Accept only a simple leading time phrase. Report titles,
                # questions, conditions and uncertainty do not assert a change.
                if structural(clause[:entity.start()]): return True
    return False


def relevant_attribution(window, subject, target, direction, terms):
    """A deliberately narrow sentence gate; unsupported formulations stay context.

    The source must name country, period, measure, direction AND causal linkage
    in the same sentence. Operator statements cannot explain national totals.
    This is source attribution, never proof of the proposed mechanism.
    """
    language = window['language']
    if language not in terms['causal'] or window['instruction_like_text']:
        return 'context'
    text = window['text']
    if contains(text, terms['injection']): return 'context'
    if contains(text, terms['operators']): return 'operator context'
    entities = terms['entities'].get(subject.geo, {}).get(language, [])
    topics = terms['topics'].get(subject.metric_id, {}).get(language, [])
    exclusions = terms['excluded_measures'].get(subject.metric_id, [])
    for sentence in re.findall(r'[^.!?;:\n]+[.!?;:\n]?', text):
        if sentence.endswith('?'): continue
        # Require the change's own clause before its causal connector. A cause
        # attached to a different series in the same sentence is only context.
        for connector in terms['causal'][language]:
            parts = re.split(r'(?<!\w)'+re.escape(connector)+r'(?!\w)', sentence, maxsplit=1, flags=re.I)
            if len(parts) != 2: continue
            change, reason = parts
            if (linked_change(change, entities, topics, terms['direction'].get(direction, {}).get(language, []), target, language)
                    and len(reason.strip().split()) >= 2
                    and not contains(change, terms['clause_boundaries'])
                    and not contains(sentence, exclusions)
                    and not contains(sentence, terms['negation'][language])):
                return 'attributed explanation'
    return 'context'


def search_details(detail, scope):
    return detail + '\n\nSearch details:\n' + scope


def honest_coverage(direction, state, scope, supported=False, *, subject, baseline, target,
                    label, operator=False):
    country = GEO_LABELS.get(subject.geo, subject.geo)
    topic = f'{country}, {label.lower()}, {baseline[:4]}–{int(target[:4])+1}'
    searched = f'We searched the reports and news we hold for {topic} (terms in English, German and Hungarian). '
    if supported:
        detail = searched + 'The passages offer reasons attributed to their sources. They do not prove what caused the change or explain its exact size.'
    elif state == 'not_covered':
        detail = f'We do not hold reports or news with searchable coverage for {topic}. We cannot explain this change from the material we hold.'
    elif state == 'source_failed':
        detail = f'We could not finish reading the reports and news we hold for {topic}. We cannot tell whether they explain this change.'
    elif state == 'not_observed':
        detail = searched + 'None explains this change.'
    else:
        detail = searched + 'The material we could read is not enough to explain this change.'
    if operator:
        detail += ' Operator reports describe individual operators; they do not explain the national change.'
    return dict(scope='Held documents', state=state, detail=search_details(detail, scope), fetch_candidates=[])


def validate(draft, expected):
    validator('schema/answer.schema.json').validate(draft)
    if draft != expected: raise ValueError('Explanation differs from checked attributed quotations')
    return deepcopy(expected)


async def checked_quote(window, handle, resolve):
    claim = dict(id='e2-quote:'+handle, text='{q1}', relation='quoted', evidence_ids=[window['evidence_id']],
        value_refs=[], quote_refs=[dict(ref='q1', passage_id=window['passage_id'], start=window['start'], end=window['end'])],
        corroborated_by=[], independence=None)
    answer = dict(status='completed', reason=None, answer_type='passage', claims=[claim], verdicts=[], coverage=[],
                  widget_refs=[], limitations=[], question=None, next_actions=[])
    checked = await validate_document_answer(answer, resolve, read_handles={handle: window}, widgets=[], document_id=window['document_id'])
    return checked['claims'][0]
