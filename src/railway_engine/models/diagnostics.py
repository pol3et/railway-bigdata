"""Operator diagnostics that never serialize provider text or frame locals."""
import logging
import traceback

from .settings import ModelUnavailable, BudgetExhausted

_ADMISSION_MESSAGES = frozenset((
    'Role priority mismatch', 'Invalid output token limit', 'ModelRunRef requires a step',
    'Request exceeds conservative input capacity', 'Input token upper bound unverified',
    'Image token upper bound unverified', 'Pinned profile unhealthy; retry a new task after cooldown',
    'Profile disabled', 'Analyst requires verified tool qualification',
    'Profile image input is unverified', 'Independent, known model family required',
    'Reasoning effort requires the Responses adapter', 'Unsupported provider adapter',
))


def model_failure_detail(exc):
    message = 'Model admission or generation failed; details withheld.'
    if isinstance(exc, (ModelUnavailable, ValueError)) and str(exc) in _ADMISSION_MESSAGES:
        message = str(exc)
    elif isinstance(exc, BudgetExhausted):
        message = 'Model budget admission refused.'
    elif isinstance(exc, TimeoutError):
        message = 'The model call stopped at its deadline or cancellation boundary.'
    name = type(exc).__name__
    return dict(exception_class=name if len(name)<=80 and name.isidentifier() else 'Exception', message=message)


def log_model_failure(exc):
    detail = model_failure_detail(exc)
    frames = []
    for frame, line in traceback.walk_tb(exc.__traceback__):
        module = frame.f_globals.get('__name__', '')
        if module.startswith('railway_engine.'):
            frames.append(f"{module.replace('.', '/')}.py:{line}:{frame.f_code.co_name}")
    logging.getLogger(__name__).warning('Model call failed: %s: %s; frames=%s',
        detail['exception_class'], detail['message'], ' <- '.join(frames))
    return detail
