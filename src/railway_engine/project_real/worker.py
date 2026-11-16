"""Narrow claims worker; real Gateway admission rather than invented allowance."""
from contextlib import contextmanager
from types import SimpleNamespace
from railway_engine.jobs.runner import Jobs
from railway_engine.jobs.worker import Worker
from railway_engine.documents.news.service import configured_service


def make_worker(dsn, *, gateway, backend=None):
    if gateway is None or not callable(getattr(gateway, 'room_left', None)):
        raise ValueError('A qualified extraction Gateway budget port is required')
    return Worker(Jobs(dsn, backend=backend, budget=gateway.room_left), lanes=['model'],
                  queue_keys=['batch.doc.claim_extract'],
                  context_factory='railway_engine.jobs.components:handler_context')


@contextmanager
def configured_worker(dsn, *, context, model, backend=None):
    # Configuration reads need only immutable request scope, never an invented
    # job run or provider call. Actual attempts receive J's real HandlerContext.
    with configured_service(SimpleNamespace(request=context), {'model':model}) as service:
        yield make_worker(dsn, gateway=service.extractor.gateway, backend=backend)
