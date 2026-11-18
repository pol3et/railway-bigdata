"""Closed, full-clause edit grammar. Only the user's words establish intent."""
from dataclasses import dataclass, replace
from decimal import Decimal
import re

from railway_engine.statistics.types import ScopeError


@dataclass(frozen=True)
class EditOperation:
    id: str
    request_span: str
    label: str
    kind: str
    base_period: str | None = None
    scale: str | None = None
    geo: str | None = None
    status: str | None = None
    depends_on: tuple[str, ...] = ()


@dataclass(frozen=True)
class EditSlots:
    widget_id: str
    version: int
    render_hash: str
    operations: tuple[EditOperation, ...]


def resolve_edit_request(text: str, *, selection: list[dict]) -> EditSlots:
    if not isinstance(text, str) or not text.strip():
        raise ScopeError('REQUEST_SCOPE_UNRESOLVED', 'An explicit edit request is required.')
    if len(text) > 2000:
        raise ScopeError('REQUEST_SCOPE_TOO_LARGE', 'Use at most 2,000 characters and eight clauses.')
    # Decimal points are retained; conjunctions never silently discard a suffix.
    clauses = [s.strip(' \t\n?!') for s in re.split(r'[,;\n]|\.(?!\d)|\band\b', text, flags=re.I) if s.strip(' \t\n?!')]
    if len(clauses) > 8:
        raise ScopeError('REQUEST_SCOPE_TOO_LARGE', 'Use at most eight clauses.')
    operations = []
    meanings = set()
    for ordinal, span in enumerate(clauses, 1):
        clause = re.sub(r'^(?:(?:could|can|would) you\s+)?(?:please\s+)?', '', span.lower()).strip()
        kind, base, scale, geo, status = 'unsupported', None, None, None, None
        label = 'Your text: “' + span[:100] + ('…' if len(span) > 100 else '') + '”'
        index = re.fullmatch(r'index(?: (?:both|it))? to (\d{4}(?:-q[1-4])?)(?:\s*=\s*(\d+(?:\.\d+)?))?', clause)
        append = re.fullmatch(r'(?:add|append) (?:the )?(?:(published) )?eu(?: (total|average))?', clause)
        marker = re.fullmatch(r'(?:show|mark|highlight) (?:which years are )?(estimates|estimated|provisional|missing|break|partial)(?: values)?', clause)
        if index and Decimal(index[2] or '100') > 0:
            kind, base, scale = 'index', index[1].upper(), index[2] or '100'
            label = f'Index to {base} = {scale}'
        elif append:
            kind = 'append'
            geo = None if append[2] == 'average' and not append[1] else 'EU27_2020'
            label = 'Append published EU total' if geo else 'EU average'
        elif marker:
            kind, status = 'status', 'estimated' if marker[1] in ('estimates', 'estimated') else marker[1]
            label = f'Show {status} values'
        meaning = (kind, base, Decimal(scale) if scale else None, geo, status, span if kind == 'unsupported' else None)
        if meaning in meanings:
            continue
        meanings.add(meaning)
        operations.append(EditOperation(str(ordinal), span, label, kind, base, scale, geo, status))
    if not operations:
        raise ScopeError('REQUEST_SCOPE_UNRESOLVED', 'An explicit edit request is required.')
    if sum(o.kind == 'index' for o in operations) > 1 or sum(o.kind == 'append' for o in operations) > 1:
        raise ScopeError('REQUEST_SCOPE_AMBIGUOUS', 'Conflicting edits need a single explicit choice.')
    if (len(selection) != 1 or selection[0].get('kind') != 'widget'
            or not all(selection[0].get(k) for k in ('widget_id', 'version', 'render_hash'))
            or type(selection[0]['version']) is not int or selection[0]['version'] < 1
            or any(selection[0].get(k) for k in ('row_ids', 'keys', 'column', 'range', 'passage_id', 'char_span'))):
        raise ScopeError('REQUEST_SCOPE_UNRESOLVED', 'Select exactly one current whole saved widget.')
    dependencies = tuple(o.id for o in operations if o.kind == 'index')
    operations = tuple(replace(o, depends_on=dependencies) if o.kind == 'append' else o for o in operations)
    return EditSlots(**{k: selection[0][k] for k in ('widget_id', 'version', 'render_hash')}, operations=operations)
