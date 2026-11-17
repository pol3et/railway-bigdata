"""Closed name-to-code table. Manifests cannot import arbitrary Python code."""
from importlib import import_module


HANDLERS = {
    'web.receipt': ('railway_engine.tools.web.skill', 'validate_receipt'),
    'ask.result': ('railway_engine.ask.execute', 'check_results'),
    'statistics.bind': ('railway_engine.runtime.routing.statistics', 'resolve_request'),
    'statistics.validate': ('railway_engine.runtime.routing.checks', 'validate_answer'),
    'exact_grid': ('railway_engine.runtime.loop.statistics_scope', 'check_results'),
    'checked_widget': ('railway_engine.runtime.loop.statistics_scope', 'check_chart'),
    'edit.bind': ('railway_engine.runtime.routing.edit_request', 'resolve_edit_request'),
    'edit.validate': ('railway_engine.runtime.loop.edit_scope', 'finish_edit'),
    'edit_receipt': ('railway_engine.runtime.loop.edit_scope', 'check_edit_receipt'),
    'widget.undo': ('railway_engine.runtime.loop.ports', 'Ports.direct_undo'),
    'capabilities.describe': ('railway_engine.runtime.routing.capabilities', 'describe'),
    'capabilities.answer': ('railway_engine.runtime.routing.capabilities', 'answer'),
    'sources.read': ('railway_engine.runtime.loop.sources', 'selected_sources'),
    'explanation.subject': ('railway_engine.runtime.loop.subject', 'explanation_subject'),
    'explanation.understood': ('railway_engine.runtime.loop.subject', 'understood'),
    'project.bind': ('railway_engine.runtime.routing.project_checks', 'project_request'),
    'project.validate': ('railway_engine.runtime.routing.project_checks', 'validate_project_answer'),
    'document.bind': ('railway_engine.runtime.routing.document_checks', 'select_document'),
    'document.validate': ('railway_engine.runtime.routing.document_checks', 'validate_document_answer'),
    'read_quotes': ('railway_engine.runtime.routing.document_checks', 'checked_window'),
    'explanation.bind': ('railway_engine.runtime.loop.subject', 'explanation_subject'),
    'explanation.validate': ('railway_engine.runtime.loop.explanation_checks', 'validate'),
    'pinned_series': ('railway_engine.runtime.loop.explanation_checks', 'pinned_series'),
    'exact_change': ('railway_engine.runtime.loop.explanation_checks', 'exact_change'),
    'relevant_attribution': ('railway_engine.runtime.loop.explanation_checks', 'relevant_attribution'),
    'honest_coverage': ('railway_engine.runtime.loop.explanation_checks', 'honest_coverage'),
}

# E2 owns these proposed implementations. Resolving the draft is permitted;
# activation and invocation are both refused until real handlers replace them.
UNIMPLEMENTED = frozenset()

# These existing host branches own their write checks. E1 cannot reinterpret
# these fields from config, so changes fail closed until a later implementation.
E1_CONSTRAINTS = {
    'statistics.bind': (['key_number', 'line'], 'data_only', 'widget'),
    'edit.bind': ([], 'data_only', 'widget'),
    'widget.undo': ([], 'none', 'widget'),
    'capabilities.describe': ([], 'none', 'none'),
    'sources.read': ([], 'none', 'none'),
    'explanation.subject': ([], 'none', 'none'),
    'explanation.bind': (['line'], 'data_only', 'widget'),
    'project.bind': (['table'], 'data_only', 'widget'),
    'document.bind': (['table'], 'data_only', 'widget'),
}


def unavailable(*args, **kwargs):
    raise NotImplementedError('Draft skill handler is not executable')


def checked_host_value(value):
    """Host-only branches already check their values before emitting events."""
    return value


def resolve(name):
    if name in UNIMPLEMENTED:
        return unavailable
    if name == 'host.checked':
        return checked_host_value
    if name not in HANDLERS:
        raise ValueError('Unknown skill handler: ' + name)
    module, path = HANDLERS[name]
    value = import_module(module)
    for part in path.split('.'):
        value = getattr(value, part)
    if not callable(value):
        raise ValueError('Skill handler is not callable: ' + name)
    return value
