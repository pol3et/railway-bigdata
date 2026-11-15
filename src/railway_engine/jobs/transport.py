"""PgQueuer 2 transport, with the domain transaction owning enqueue and dequeue.

This synchronous worker drives the library's coroutine query API with a small
Driver adapter. No second event loop, listener, retry ledger or flow truth runs.
Library tables are in job_queue, separate from the eighty business tables.
"""

import asyncio
from datetime import timedelta
from uuid import uuid4

from psycopg import RawCursor
from psycopg.rows import dict_row


class _Driver:
    def __init__(self, connection):
        if not connection.autocommit:
            raise ValueError("transport connection requires autocommit")
        self.connection = connection

    async def fetch(self, query, *args):
        with RawCursor(self.connection, row_factory=dict_row) as cursor:
            cursor.execute(query, args or None)
            return cursor.fetchall()

    async def execute(self, query, *args):
        with RawCursor(self.connection) as cursor:
            cursor.execute(query, args or None)
            return cursor.statusmessage or ""

    async def notify(self, channel, payload):
        await self.execute("SELECT pg_notify($1,$2)", channel, payload)


def queries(connection):
    from pgqueuer.domain.settings import DBSettings
    from pgqueuer.queries import Queries

    return Queries(
        _Driver(connection),
        settings=DBSettings(db_schema="job_queue", durability="durable"),
    )


def install(connection):
    q = queries(connection)
    if not asyncio.run(q.schema_is_installed()):
        asyncio.run(q.install())


def enqueue(connection, run):
    delay = max(
        timedelta(0),
        run["run_after"]
        - connection.execute("SELECT clock_timestamp() AS t").fetchone()["t"],
    )
    asyncio.run(
        queries(connection).enqueue(
            f"{run['lane']}:{run['queue_key']}:{run['priority']}",
            str(run["id"]).encode(),
            priority=run["priority"],
            execute_after=delay,
            dedupe_key=str(run["id"]),
            on_conflict="skip",
        )
    )


def dequeue(connection, entrypoints):
    from pgqueuer.ports.repository import EntrypointExecutionParameter

    if not entrypoints:
        return None
    jobs = asyncio.run(
        queries(connection).dequeue(
            1,
            {e: EntrypointExecutionParameter(0) for e in entrypoints},
            uuid4(),
            None,
            timedelta(minutes=5),
        )
    )
    return jobs[0] if jobs else None


def ack(connection, job):
    if job is not None:
        asyncio.run(queries(connection).log_jobs([(job, "successful", None)]))


def defer(connection, job, seconds=0.1):
    if job is not None:
        asyncio.run(
            queries(connection).retry_job(job, timedelta(seconds=seconds), None)
        )


def heartbeat(connection, job):
    if job is not None:
        asyncio.run(queries(connection).update_heartbeat([job.id]))


def discard_run(connection, run_id):
    """A dead domain attempt must not leave a picked library delivery behind."""
    from pgqueuer.domain.models import Job

    row = connection.execute(
        "SELECT * FROM job_queue.pgqueuer WHERE dedupe_key=%s FOR UPDATE",
        (str(run_id),),
    ).fetchone()
    if row is not None:
        ack(connection, Job.model_validate(row))
