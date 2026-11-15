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


def admit(db, context, question, client_request_id):
    task=str(uuid5(UUID(context['conversation_id']),client_request_id))
    now=datetime.now(UTC).isoformat().replace('+00:00','Z')
    context=context | dict(agent_run_id=None,tool_call_id=None,task_id=task,turn_id=task,system_asof=now,source_asof=now)
    payload=dict(role='user',parts=[dict(type='text',text=question)],client_request_id=client_request_id)
    with db.transaction():
        db.execute("SET LOCAL statement_timeout='3s'")
        admitted=db.execute('SELECT conv.cli_admit(%s,%s,%s)',(Jsonb(context),Jsonb(payload),client_request_id)).fetchone()[0]
    run=admitted['run']
    context=context | dict(agent_run_id=run['id'],task_id=run['task_id'],turn_id=run['task_id'])
    message=dict(conversation_id=context['conversation_id'],client_request_id=client_request_id,
        message=dict(id=admitted['message']['id'],text=question),selection=[],answer_to=None,report_id=None)
    validator('schema/stream.schema.json#/$defs/ChatRequest').validate(message)
    return context,message,run if admitted['seen'] else None


async def ask(db, context, question, client_request_id, *, entry=None, cancel=None, seconds=45):
    from .service import run_turn
    from .ports import TurnFailure
    context,message,previous=admit(db,context,question,client_request_id)
    if previous is not None:
        if previous['status']=='running':
            raise TurnFailure('ALREADY_RUNNING','This request already has an active or interrupted run; it will not be resent.')
        return dict(run_id=previous['id'],question=question,events=previous['task_state_after']['events'],replayed=True)
    cancel=cancel or asyncio.Event()
    events=[]
    try:
        async for event in (entry or run_turn)(context['workspace_id'],context['conversation_id'],message,
                context=context,cancel=cancel,deadline=time.monotonic()+seconds):
            events.append(event)
        if not events or events[-1]['type']!='data-run':
            raise TurnFailure('INTERNAL_ERROR','Runtime did not finish.')
    except BaseException:
        cancel.set()
        with db.transaction():
            db.execute("SET LOCAL statement_timeout='3s'")
            ServingStore(db).finish_run(context,context['agent_run_id'],dict(status='failed',terminal_reason='HOST_INTERRUPTED',task_state_after={'events':events}))
        raise
    terminal=events[-1]['data']
    with db.transaction():
        db.execute("SET LOCAL statement_timeout='3s'")
        # Serialize final message and terminal state with every tool's commit fence.
        db.execute('SELECT conv.guard_run(%s,clock_timestamp()+interval \'3 seconds\')',(Jsonb(context),))
        final=None
        if terminal['status'] in ('completed','partial','refused'):
            final=ServingStore(db).append_message(context,dict(role='assistant',parts=events,client_request_id=client_request_id+':answer'))['id']
        ServingStore(db).finish_run(context,context['agent_run_id'],dict(status=terminal['status'],terminal_reason=terminal['finish_reason'],
            task_state_after={'events':events},totals=terminal,final_message_id=final))
    return dict(run_id=context['agent_run_id'],question=question,events=events,replayed=False)
