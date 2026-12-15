"""Passage-only answer checks; semantic relevance remains an evaluation property."""
from copy import deepcopy
import re
import unicodedata

from railway_engine.calculations import CalculationError
from railway_engine.calculations.contracts import validator
from railway_engine.tools.evidence.quotes import _available


UNSUPPORTED_PREMISE_NOTICE = ('The held documents do not support the requested conclusion. '
    'The quotations below show what they do say; they are not proof of that conclusion.')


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
    ids = (document_id,) if isinstance(document_id, str) else tuple(document_id)
    if (window['document_id'] not in ids or window['end'] < window['start']
            or len(window['text']) != window['end']-window['start']):
        raise ValueError('Read differs from the selected report or exact Unicode window')
    return window


def _token_boundary(text, offset):
    """Keep Unicode words and connected numeric/date components indivisible."""
    if offset in (0, len(text)):
        return True
    def word(char):
        return char.isalnum() or char == '_' or unicodedata.category(char).startswith('M')
    left, right = text[offset-1], text[offset]
    if left in '-−+' and right.isdecimal():
        return False
    if word(left) and word(right):
        return False
    # PDF text layers can split a number across whitespace or line breaks.
    if left.isdecimal() and right.isspace():
        following = text[offset:].lstrip()
        if following and following[0].isdecimal():
            return False
    if right.isdecimal() and left.isspace():
        preceding = text[:offset].rstrip()
        if preceding and preceding[-1].isdecimal():
            return False
    # Separators inside a numeric token belong to that token, on both sides.
    for i in (offset-1, offset):
        if (0 < i < len(text)-1 and text[i] in '.,:/-–' and
                text[i-1].isdecimal() and text[i+1].isdecimal()):
            return False
    return True


def _window_boundary(window, offset):
    relative=offset-window['start']
    if not _token_boundary(window['text'],relative):
        return False
    source=window['locator']['selector'].get('quote')
    if isinstance(source,str) and source[window['start']:window['end']]==window['text']:
        return _token_boundary(source,offset)
    # A truncated read alone cannot prove that its edge is a token boundary.
    return not (relative==0 and window['start']>0 or
                relative==len(window['text']) and window['next_offset'] is not None)


async def validate_document_answer(draft, resolve_quote, *, read_handles, widgets, document_id):
    """read_handles maps authorized TF handles to the unchanged windows read.

    The callback wraps TF resolve_quote with task context/manifest already bound.
    Its returned text is the sole display authority; no model-written prose passes.
    """
    validator('schema/answer.schema.json').validate(draft)
    if (draft['status'] not in ('completed','partial') or draft['answer_type'] != 'passage'
            or draft['reason'] or draft['verdicts'] or draft['question'] or draft['next_actions']
            or draft['coverage'] or draft['limitations'] or 'limitation' in draft
            or draft['widget_refs'] != widgets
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
        for window in matching:
            checked_window(window, document_id)
            if not all(_window_boundary(window, edge)
                       for edge in (ref['start'], ref['end'])):
                raise ValueError('Quote must start and end on token boundaries')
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
