"""Passage-only answer checks; semantic relevance remains an evaluation property."""
from copy import deepcopy
import re

from railway_engine.calculations import CalculationError
from railway_engine.calculations.contracts import validator
from railway_engine.tools.evidence.quotes import _available


def is_document_question(text):
    """Invoke on current user text only, never on tool results or source titles."""
    return isinstance(text, str) and bool(re.search(r'\b(audit|document|passage|quote|quotation|report says)\b', text, re.I))


def is_document_choice(text):
    """A user-selected report starts a fresh, explicitly scoped document task."""
    return isinstance(text,str) and bool(re.fullmatch(r'document:[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}',text))


class DocumentChoice(ValueError):
    def __init__(self, candidates):
        self.candidates = candidates
        super().__init__('Select one stored report before quoting.')


def select_document(candidates, selected=None):
    ids = list(dict.fromkeys(candidates))
    if selected is not None:
        if selected not in ids: raise ValueError('Selected report is outside the frozen candidates')
        return selected
    if not ids: raise CalculationError('ITEM_NOT_FOUND', 'No matching stored report is held.')
    if len(ids) > 1: raise DocumentChoice(ids)
    return ids[0]


def checked_window(window, document_id):
    validator('schema/document-read.schema.json').validate(window)
    _available(window)
    if (window['document_id'] != document_id or window['end'] < window['start']
            or len(window['text']) != window['end']-window['start']):
        raise ValueError('Read differs from the selected report or exact Unicode window')
    return window


async def validate_document_answer(draft, resolve_quote, *, read_handles, widgets, document_id):
    """read_handles maps authorized TF handles to the unchanged windows read.

    The callback wraps TF resolve_quote with task context/manifest already bound.
    Its returned text is the sole display authority; no model-written prose passes.
    """
    validator('schema/answer.schema.json').validate(draft)
    if (draft['status'] not in ('completed','partial') or draft['answer_type'] != 'passage'
            or draft['reason'] or draft['verdicts'] or draft['question'] or draft['next_actions']
            or draft['coverage'] or draft['limitations'] or draft['widget_refs'] != widgets
            or not draft['claims'] or not 1 <= len(read_handles) <= 256):
        raise ValueError('Answer is outside the implemented passage checks')
    checked = deepcopy(draft); seen = set()
    for claim in checked['claims']:
        if (claim['id'] in seen or claim['relation'] != 'quoted' or claim['value_refs']
                or claim['corroborated_by'] or claim['independence'] is not None
                or len(claim['quote_refs']) != 1):
            raise ValueError('Only one authorized quotation per unique claim is supported')
        seen.add(claim['id'])
        ref = claim['quote_refs'][0]
        if claim['text'] != '{' + ref['ref'] + '}':
            raise ValueError('Display text must be exactly one quote placeholder')
        matching = [w for w in read_handles.values() if w['passage_id'] == ref['passage_id']
                    and w['start'] <= ref['start'] < ref['end'] <= w['end']]
        if not matching or ref['end']-ref['start'] > 1500:
            raise ValueError('No task-owned read covers the quote')
        for window in matching: checked_window(window, document_id)
        resolved = await resolve_quote(ref['passage_id'], ref['start'], ref['end'], read_handles=list(read_handles))
        if (resolved['passage_id'] != ref['passage_id'] or resolved['start'] != ref['start']
                or resolved['end'] != ref['end'] or resolved['offset_unit'] != 'unicode_code_point'
                or claim['evidence_ids'] != resolved['evidence_ids']
                or any(resolved['evidence_ids'] != [w['evidence_id']] for w in matching)
                or any(resolved['text'] != w['text'][ref['start']-w['start']:ref['end']-w['start']] for w in matching)):
            raise ValueError('Quote resolution differs from the authorized read')
        claim['text'] = resolved['text']
    validator('schema/answer.schema.json').validate(checked)
    return checked


async def document_display(answer, resolve_quote, *, read_handles, widgets, document_id):
    """ST calls this before persistence; replay reads these saved checked segments."""
    draft=deepcopy(answer)
    for claim in draft['claims']:
        if len(claim['quote_refs'])!=1: raise ValueError('Expected one quotation')
        claim['text']='{'+claim['quote_refs'][0]['ref']+'}'
    checked=await validate_document_answer(draft,resolve_quote,read_handles=read_handles,widgets=widgets,document_id=document_id)
    if checked!=answer: raise ValueError('Display differs from the server-resolved answer')
    return dict(claims=[dict(claim_id=c['id'],segments=[dict(kind='quote',text=c['text'],ref=c['quote_refs'][0],evidence_ids=c['evidence_ids'])]) for c in checked['claims']])
