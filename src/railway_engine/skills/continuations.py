"""Typed entry points; their executors validate durable state and scope.

Ordinary text has no route here, including help, undo and selected follow-ups.
"""
from .selection import Selection


def typed_selection(request, *, registry):
    from railway_engine.runtime.routing.document_checks import is_document_choice
    if request.get('action') is not None:
        ident, route, source, rule = 'statistics', 'statistics', 'direct', 'statistics.chip'
    elif is_document_choice((request.get('message') or {}).get('text')):
        ident, route, source, rule = 'document-question', 'document', 'direct', 'document.choice'
    elif request.get('answer_to') is not None:
        ident, route, source, rule = 'widget-edit', 'edit', 'pending', 'pending.answer'
    else:
        return None
    if ident not in registry.active:
        raise ValueError('The typed continuation skill is unavailable')
    return Selection(registry.active[ident], registry.digest, route, source, rule)
