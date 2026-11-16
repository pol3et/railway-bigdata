"""Lifecycle adapter for CLI callers; stream hosts own their own lifecycle."""
from railway_engine.storage import Storage
import asyncio
from datetime import UTC, datetime
import time
from uuid import UUID, uuid5

from psycopg.types.json import Jsonb
from railway_engine.db.serving import ServingStore
from railway_engine.calculations.contracts import validator


class ModelStorage(Storage):
    """R's byte store with a narrow metadata reader for system model artifacts."""
    def _row(self, sha):
        from datetime import datetime
        row = self.scalar("SELECT raw.model_artifact(%s)", (sha,))
        if row is not None:
            row["stored_at"] = datetime.fromisoformat(row["stored_at"])
        return row


def request(context, question, client_request_id):
    if not isinstance(question,str) or not question.strip() or len(question)>20000:
        raise ValueError('INVALID_REQUEST')
    message=dict(conversation_id=context['conversation_id'],client_request_id=client_request_id,
        message=dict(id=str(uuid5(UUID(context['conversation_id']),client_request_id)),text=question),
        selection=[],answer_to=None,report_id=None)
    validator('schema/stream.schema.json#/$defs/ChatRequest').validate(message)
    return message


def store_for(db, context, *, deadline=None, cancel=None):
    from railway_engine.api.stream.store import Store
    from railway_engine.models.bounded_io import connection_config
    config=connection_config(db,deadline=deadline,cancel=cancel)
    return Store(config,config,context['workspace_id'],context['user_id'])


def admit(db, context, question, client_request_id):
    # Kept for qualification callers. New admissions always carry a lease.
    store=store_for(db,context)
    message=request(context,question,client_request_id)
    admission=store.admit(message)
    previous=None
    if admission['replayed']:
        previous=dict(id=admission['run_id'],status='running' if admission['active'] else 'ended')
    return admission['context'],message,previous


async def ask(db, context, question, client_request_id, *, entry=None, cancel=None, seconds=45):
    from .service import run_turn
    from .ports import TurnFailure
    from railway_engine.models.bounded_io import BoundedIO
    from railway_engine.runtime.lifecycle import call, produce
    # The shared stream currently supports the standard 45-second profile.
    deadline=time.monotonic()+min(seconds,45)
    message=request(context,question,client_request_id)
    cancel=cancel or asyncio.Event()
    store=store_for(db,context,deadline=deadline,cancel=cancel)
    with BoundedIO('lifecycle',store.config(),deadline=deadline,cancel=cancel) as io:
        await call(io,'reconcile')
        admission=await call(io,'admit',request=message)
        if admission['replayed'] and admission['active']:
            raise TurnFailure('ALREADY_RUNNING','This request already has an active run; it will not be resent.')
        if not admission['replayed']:
            await produce(store,entry or run_turn,admission,cancel,_io=io,_deadline=deadline)
        if cancel.is_set() or io.process is None:
            with BoundedIO('lifecycle',store.config(),deadline=deadline,cancel=None) as reader:
                journal=await call(reader,'read',run=admission['run_id'])
        else:
            journal=await call(io,'read',run=admission['run_id'])
        if journal['active']:
            raise TurnFailure('FINALIZATION_PENDING','Run closure is deferred to lease reconciliation.')
        return dict(run_id=admission['run_id'],question=question,
                    events=[item['event'] for item in journal['events']],replayed=admission['replayed'])
