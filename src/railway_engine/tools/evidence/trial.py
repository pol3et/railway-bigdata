"""In-process evidence view seam; ordinary requests have no bound observer.

Only the evaluation host binds this scope. Nothing arrives over request metadata
or environment variables, and no callback is installed on the MCP server.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass


@dataclass
class _Scope:
    run_id: str
    observer: object
    active: bool = True


_current = ContextVar('railway_trial_evidence', default=None)


@contextmanager
def bind(run_id, observer):
    scope = _Scope(run_id, observer)
    token = _current.set(scope)
    try:
        yield
    finally:
        # Copied child-task contexts must not retain a live scope after exit.
        scope.active = False
        _current.reset(token)


def active(context):
    scope = _current.get()
    return scope is not None and scope.active and context.get('agent_run_id') == scope.run_id


def deliver(kind, name, value, context):
    if not active(context):
        return value
    return _current.get().observer(kind, name, value)
