"""Bounded process workers: terminate timed-out or cancelled handler processes."""

import multiprocessing
from contextlib import contextmanager, nullcontext
from importlib import import_module
from psycopg import sql
import time
from dataclasses import dataclass
from uuid import uuid4

from jsonschema import ValidationError

from .registry import handler_for
from .runner import JobContext, Jobs, LeaseLost


class JobError(Exception):
    def __init__(self, code, retry_after=None):
        self.code, self.retry_after = code, retry_after
        super().__init__(code)


@dataclass
class HandlerContext:
    jobs: Jobs
    claim: object

    @property
    def request(self):
        r = self.claim.run
        return JobContext(
            r["workspace_id"],
            r["request_id"],
            r["requested_by_user_id"],
            r["conversation_id"],
            r["agent_run_id"],
            r["turn_id"],
            r["root_run_id"],
        )

    @contextmanager
    def writer(self, connection):
        role = self.claim.processor['owner_role']
        if role not in {'acq_writer', 'doc_writer', 'review_writer'}:
            raise ValueError('unsupported domain writer')
        row = connection.execute("SELECT current_setting('role') AS role").fetchone()
        previous = row['role'] if isinstance(row, dict) else row[0]
        connection.execute(sql.SQL('SET LOCAL ROLE {}').format(sql.Identifier(role)))
        try:
            yield connection
        finally:
            # A failed SQL statement leaves an aborted transaction; rollback by
            # the outer fence also restores SET LOCAL ROLE.
            from psycopg.pq import TransactionStatus
            if connection.info.transaction_status != TransactionStatus.INERROR:
                connection.execute(sql.SQL('SET LOCAL ROLE {}').format(sql.Identifier(previous)))

    def progress(self, **metadata):
        self.jobs.progress(self.claim, **metadata)

    def publish(self, result, write=None, *, continuations=()):
        with self.jobs.publication(self.claim) as connection:
            if write:
                if self.claim.processor['owner_role'] in {'acq_writer', 'doc_writer', 'review_writer'}:
                    with self.writer(connection):
                        write(connection)
                else:
                    write(connection)
            self.jobs.complete(
                self.claim, result, connection=connection, continuations=continuations
            )
        return result


def _invoke(dsn, backend, claim, pipe, context_factory=None):
    try:
        jobs = Jobs(dsn, backend=backend)
        if context_factory:
            module, name = context_factory.split(':')
            factory = getattr(import_module(module), name)
            context = factory(jobs, claim)
        else:
            context = nullcontext(HandlerContext(jobs, claim))
        with context as ctx:
            result = handler_for(claim.processor)(ctx, claim.run["payload"])
        pipe.send(("ok", result, None))
    except JobError as exc:
        pipe.send(("error", exc.code, exc.retry_after))
    except Exception:  # noqa: BLE001 - sanitize arbitrary component errors at the process boundary
        # Never serialize exception messages, publisher bodies or credentials.
        pipe.send(("error", "handler_error", None))
    finally:
        pipe.close()


class Worker:
    def __init__(self, jobs, *, lanes, queue_keys, min_priority=0, name=None, context_factory=None, health_path=None):
        self.jobs, self.lanes, self.queue_keys = jobs, lanes, queue_keys
        self.context_factory, self.health_path = context_factory, health_path
        self.min_priority, self.name = min_priority, name or str(uuid4())

    def stamp(self):
        if self.health_path is not None:
            from .health import write_stamp
            write_stamp('worker', self.queue_keys, self.health_path)

    def run_once(self, stop=None):
        self.stamp()
        claim = self.jobs.claim(
            self.name,
            lanes=self.lanes,
            queue_keys=self.queue_keys,
            min_priority=self.min_priority,
        )
        if claim is None:
            return False
        context = multiprocessing.get_context("spawn")
        receive, send = context.Pipe(duplex=False)
        process = context.Process(
            target=_invoke, args=(self.jobs.dsn, self.jobs.backend, claim, send, self.context_factory)
        )
        started = time.monotonic()
        heartbeat = started + claim.processor["heartbeat_s"]
        process.start()
        send.close()
        outcome = None
        try:
            stamped = time.monotonic()
            while process.is_alive():
                if stop is not None and stop.is_set():
                    return True  # finally terminates child; lease expiry fences recovery.
                if time.monotonic() - stamped >= 10:
                    self.stamp()
                    stamped = time.monotonic()
                if receive.poll(0.05):
                    try:
                        outcome = receive.recv()
                    except EOFError:
                        pass
                    break
                now = time.monotonic()
                if now - started >= claim.processor["timeout_s"]:
                    process.terminate()
                    process.join(2)
                    self.jobs.reap()
                    return True
                if now >= heartbeat:
                    if not self.jobs.heartbeat(claim):
                        process.terminate()
                        process.join(2)
                        self.jobs.reap()
                        return True
                    heartbeat = now + claim.processor["heartbeat_s"]
            process.join(1)
            if outcome is None and receive.poll():
                try:
                    outcome = receive.recv()
                except EOFError:
                    pass
            with self.jobs.connection() as db:
                row = db.execute(
                    "SELECT status FROM ops.run WHERE id=%s", (claim.run["id"],)
                ).fetchone()
            if row["status"] == "succeeded":
                return True  # Handler atomically published its own effects/result.
            try:
                if outcome and outcome[0] == "ok":
                    try:
                        self.jobs.complete(claim, outcome[1])
                    except ValidationError:
                        self.jobs.fail(claim, "result_schema")
                else:
                    self.jobs.fail(
                        claim,
                        outcome[1] if outcome else "handler_error",
                        retry_after=outcome[2] if outcome else None,
                    )
            except LeaseLost:
                self.jobs.reap()
            return True
        finally:
            if process.is_alive():
                process.terminate()
                process.join(2)
                if process.is_alive():
                    process.kill()
                    process.join()
            receive.close()
            process.close()

    def run(self, stop):
        while not stop.is_set():
            if not self.run_once(stop):
                stop.wait(0.2)
