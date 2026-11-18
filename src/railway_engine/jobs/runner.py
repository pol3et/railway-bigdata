import hashlib
import json
import os
import random
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from uuid import UUID

import psycopg
from jsonschema import validate, Draft202012Validator
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from . import transport
from .registry import PRIORITIES, validate_manifest

ACTIVE = ("queued", "held", "running", "succeeded")
TERMINAL = ("succeeded", "failed", "cancelled")


class LeaseLost(RuntimeError):
    """No publication is allowed after cancellation or loss of a worker lease."""


class ScopeError(ValueError):
    pass


@dataclass(frozen=True)
class JobContext:
    workspace_id: UUID
    request_id: UUID
    user_id: UUID | None = None
    conversation_id: UUID | None = None
    agent_run_id: UUID | None = None
    turn_id: UUID | None = None
    root_run_id: UUID | None = None


@dataclass(frozen=True)
class Claim:
    run: dict
    processor: dict
    worker: str
    transport_job: object = None


def retry_delay(attempt, backoff, retry_after=None):
    if retry_after is not None:
        try:
            return max(0.0, float(retry_after))
        except (ValueError, TypeError):
            parsed = parsedate_to_datetime(retry_after)
            return max(0.0, (parsed - datetime.now(UTC)).total_seconds())
    base = min(backoff["cap_s"], backoff["base_s"] * 2 ** (attempt - 1))
    return min(backoff["cap_s"], base * random.uniform(0.8, 1.2))


def payload_identity(processor, payload):
    """Opted-in payload alternatives use content identity; legacy templates stay exact."""
    schema = processor["payload_schema"]
    alternatives = schema.get("oneOf", [schema])
    canonical = any(
        v.get("x-idempotency") == "canonical/1"
        and Draft202012Validator(v).is_valid(payload)
        for v in alternatives
    )
    if not canonical:
        return processor["idempotency_template"].format_map(payload)
    raw = json.dumps(
        ["job-payload/1", processor["processor_key"], payload],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
    ).encode()
    return "payload/1:" + hashlib.sha256(raw).hexdigest()


class Jobs:
    """Each operation owns a short transaction. Handlers publish through publication.

    budget is G's room_left(role) port (integer micro-dollar money_left; null for no monetary cap). Missing
    budget integration fails closed. It is admission only; G must atomically
    reserve again before any remote call, never relying on this snapshot.
    """

    def __init__(self, dsn, *, backend=None, budget=None):
        self.dsn = dsn
        self.backend = backend or os.environ.get("RAIL_JOB_BACKEND", "thin-ledger")
        if self.backend not in ("thin-ledger", "pgqueuer"):
            raise ValueError("RAIL_JOB_BACKEND must be thin-ledger or pgqueuer")
        self.budget = budget

    @contextmanager
    def connection(self):
        with psycopg.connect(self.dsn, autocommit=True, row_factory=dict_row) as db:
            yield db

    def install_transport(self):
        if self.backend == "pgqueuer":
            with self.connection() as db, db.transaction():
                db.execute(
                    "SELECT pg_advisory_xact_lock(hashtextextended('job-transport-install',0))"
                )
                transport.install(db)
                for run in db.execute(
                    "SELECT * FROM ops.run WHERE status='queued' AND processor_key IS NOT NULL"
                ).fetchall():
                    transport.enqueue(db, run)

    def register(self, manifest):
        validate_manifest(manifest)
        # DA stores event schemas as an object and conformance refs as text.
        manifest = manifest | {
            "concurrency_cap": manifest["concurrency_cap"] or 2147483647,
            "event_fields": {
                k: manifest["result_schema"]["properties"][k]
                for k in manifest["event_fields"]
            },
            "test_ref": json.dumps(manifest["test_ref"], sort_keys=True),
        }
        with self.connection() as db, db.transaction():
            self._lock(db, "registry:" + manifest["processor_key"])
            db.execute("SELECT ops.register_processor(%s)", (Jsonb(manifest),))

    @staticmethod
    def _lock(db, key):
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))

    @staticmethod
    def _processor(db, key):
        row = db.execute(
            "SELECT * FROM ops.processor WHERE processor_key=%s", (key,)
        ).fetchone()
        if row is None:
            raise ValueError(f"unregistered processor: {key}")
        return row

    @staticmethod
    def _scope(db, run_id, context, *, lock=False):
        row = db.execute(
            "SELECT * FROM ops.run WHERE id=%s AND workspace_id=%s"
            + (" FOR UPDATE" if lock else ""),
            (run_id, context.workspace_id),
        ).fetchone()
        if row is None or (
            context.conversation_id is not None
            and row["conversation_id"] != context.conversation_id
        ):
            raise ScopeError("run is outside request scope")
        return row

    @staticmethod
    def _event(db, run, kind, data):
        # Commit-order serialization of event IDs: a replay cursor cannot skip an
        # earlier allocated sequence from an as-yet uncommitted transaction.
        Jobs._lock(db, "ops-run-event-sequence")
        seq = db.execute(
            "INSERT INTO ops.run_event(run_id,root_run_id,workspace_id,conversation_id,turn_id,kind,data) VALUES (%s,%s,%s,%s,%s,%s,%s) RETURNING seq",
            (
                run["id"],
                run["root_run_id"],
                run["workspace_id"],
                run["conversation_id"],
                run["turn_id"],
                kind,
                Jsonb(data),
            ),
        ).fetchone()["seq"]
        db.execute("SELECT pg_notify('ops_run_event',%s)", (str(seq),))

    def _enqueue(self, db, run):
        if self.backend == "pgqueuer":
            transport.enqueue(db, run)

    def submit(
        self,
        processor_key,
        payload,
        priority_class,
        parent_run_id=None,
        conversation_id=None,
        *,
        context,
        host_key=None,
        cost_estimate_micro_usd=0,
        connection=None,
        job_id=None,
        trigger=None,
        requested_by=None,
    ):
        if connection is None:
            with self.connection() as db, db.transaction():
                return self.submit(
                    processor_key,
                    payload,
                    priority_class,
                    parent_run_id,
                    conversation_id,
                    context=context,
                    host_key=host_key,
                    cost_estimate_micro_usd=cost_estimate_micro_usd,
                    connection=db,
                    job_id=job_id,
                    trigger=trigger,
                    requested_by=requested_by,
                )
        db = connection
        processor = self._processor(db, processor_key)
        validate(payload, processor["payload_schema"])
        if priority_class not in PRIORITIES or cost_estimate_micro_usd < 0:
            raise ValueError("invalid priority or cost estimate")
        if conversation_id is not None and conversation_id != context.conversation_id:
            raise ScopeError("conversation must match immutable context")
        parent = None
        if parent_run_id is not None:
            parent_root = self._scope(db, parent_run_id, context)["root_run_id"]
            self._lock(db, "tree:" + str(parent_root))
            parent = self._scope(db, parent_run_id, context, lock=True)
            if parent["cancel_requested"] or parent["status"] == "cancelled":
                raise LeaseLost("parent was cancelled")
            if any(
                parent[k] != getattr(context, k)
                for k in ("conversation_id", "agent_run_id", "turn_id")
            ):
                raise ScopeError("children must preserve attribution")
        identity = payload_identity(processor, payload)
        # Workspace and conversation are part of the uniqueness domain; never
        # disclose a run belonging to another workspace as a duplicate.
        key = hashlib.sha256(
            json.dumps(
                [
                    str(context.workspace_id),
                    str(context.conversation_id),
                    processor_key,
                    identity,
                ],
                separators=(",", ":"),
            ).encode()
        ).hexdigest()
        self._lock(db, "submit:" + key)
        existing = db.execute(
            "SELECT id FROM ops.run WHERE idempotency_key=%s AND status=ANY(%s)",
            (key, list(ACTIVE)),
        ).fetchone()
        if existing:
            return {"run_id": existing["id"], "duplicate_of": existing["id"]}
        run_id = db.execute("SELECT uuidv7() AS id").fetchone()["id"]
        root = parent["root_run_id"] if parent else run_id
        if context.root_run_id is not None and context.root_run_id != root:
            raise ScopeError("root must match parent attribution")
        row = {
            "id": run_id,
            "job_id": job_id,
            "processor_key": processor_key,
            "root_run_id": root,
            "parent_run_id": parent_run_id,
            "retry_of_run_id": None,
            "attempt": 1,
            "final": False,
            "workspace_id": context.workspace_id,
            "trigger": trigger or ("continuation" if parent else "manual"),
            "requested_by_kind": requested_by
            or ("user" if context.user_id else "system"),
            "requested_by_user_id": context.user_id,
            "conversation_id": context.conversation_id,
            "agent_run_id": context.agent_run_id,
            "turn_id": context.turn_id,
            "request_id": context.request_id,
            "lane": processor["lane"],
            "queue_key": processor["queue_key"],
            "host_key": host_key,
            "priority": PRIORITIES[priority_class],
            "idempotency_key": key,
            "payload": payload,
            "status": "queued",
            "max_attempts": processor["max_attempts"],
            "cost_estimate_micro_usd": cost_estimate_micro_usd,
        }
        run = self._insert(db, row)
        self._enqueue(db, run)
        self._event(
            db,
            run,
            "queued",
            {"processor_key": processor_key, "priority_class": priority_class},
        )
        return {"run_id": run_id, "duplicate_of": None}

    @staticmethod
    def _insert(db, row):
        columns = list(row)
        statement = psycopg.sql.SQL(
            "INSERT INTO ops.run ({}) VALUES ({}) RETURNING *"
        ).format(
            psycopg.sql.SQL(",").join(map(psycopg.sql.Identifier, columns)),
            psycopg.sql.SQL(",").join(psycopg.sql.Placeholder() for _ in columns),
        )
        return db.execute(
            statement,
            [Jsonb(row[k]) if isinstance(row[k], dict) else row[k] for k in columns],
        ).fetchone()

    def claim(self, worker, *, lanes, queue_keys, min_priority=0):
        job = None
        if self.backend == "pgqueuer":
            # Commit the library's claim before locking domain rows. A crash
            # here is recovered by PgQueuer's heartbeat timeout. Holding both
            # locks would invert cancel/reaper's domain -> delivery ordering.
            with self.connection() as db, db.transaction():
                entries = db.execute(
                    "SELECT DISTINCT lane,queue_key,priority FROM ops.run WHERE status='queued' AND lane=ANY(%s) AND queue_key=ANY(%s) AND priority >= %s",
                    (lanes, queue_keys, min_priority),
                ).fetchall()
                job = transport.dequeue(
                    db,
                    [f"{r['lane']}:{r['queue_key']}:{r['priority']}" for r in entries],
                )
            if not job:
                return None
        with self.connection() as db, db.transaction():
            if self.backend == "pgqueuer":
                run = db.execute(
                    "SELECT * FROM ops.run WHERE id=%s FOR UPDATE",
                    (UUID(job.payload.decode()),),
                ).fetchone()
                if run is None or run["status"] != "queued":
                    transport.ack(db, job)
                    return None
            else:
                run = db.execute(
                    "SELECT * FROM ops.run WHERE status='queued' AND lane=ANY(%s) AND queue_key=ANY(%s) AND priority >= %s AND run_after <= clock_timestamp() ORDER BY priority DESC,queued_at,id FOR UPDATE SKIP LOCKED LIMIT 1",
                    (lanes, queue_keys, min_priority),
                ).fetchone()
                if not run:
                    return None
            processor = self._processor(db, run["processor_key"])
            # A queued retry may have been created by an older runner before an
            # admitted attempt was reconciled. Fence it before invoking a handler.
            if self._hold_unresolved(db, run, job):
                return None
            # Lock order: run -> processor/resource -> host -> event sequence.
            capacity_key = (
                "heavy-local"
                if run["lane"] in ("doc", "embed")
                else "processor:" + run["processor_key"]
            )
            self._lock(db, capacity_key)
            if run["lane"] in ("doc", "embed"):
                busy = db.execute(
                    "SELECT count(*) AS n FROM ops.run WHERE status='running' AND queue_key<>'flow' AND lane IN ('doc','embed')"
                ).fetchone()["n"]
                cap = 1
            else:
                busy = db.execute(
                    "SELECT count(*) AS n FROM ops.run WHERE status='running' AND queue_key<>'flow' AND processor_key=%s",
                    (run["processor_key"],),
                ).fetchone()["n"]
                cap = processor["concurrency_cap"]
            if cap is not None and busy >= cap:
                self._defer(db, run, job)
                return None
            if processor["cost_class"] == "model":
                room = (
                    self.budget(processor["model_role_label"]) if self.budget else None
                )
                if (
                    not room
                    or room["state"] == "off"
                    or room["calls_left_today"] <= 0
                    or (
                        room["money_left"] is not None
                        and room["money_left"] < run["cost_estimate_micro_usd"]
                    )
                ):
                    self._hold(db, run, "budget", job)
                    return None
            if run["host_key"]:
                host = db.execute(
                    "SELECT *,clock_timestamp() AS clock FROM ops.host_budget WHERE host_key=%s FOR UPDATE",
                    (run["host_key"],),
                ).fetchone()
                if host is None:
                    self._hold(db, run, "approval", job)
                    return None
                if host["paused_until"] and host["paused_until"] > host["clock"]:
                    self._hold(
                        db,
                        run,
                        "circuit_open"
                        if host["consecutive_failures"] >= 5
                        else "host_paused",
                        job,
                    )
                    return None
                elapsed = max(0, (host["clock"] - host["refilled_at"]).total_seconds())
                tokens = min(
                    float(host["burst"]),
                    float(host["tokens"]) + elapsed * float(host["rate_per_min"]) / 60,
                )
                capacity = host["max_concurrent"]
                if (
                    processor["cost_class"] == "model"
                    and run["queue_key"] != "interactive"
                ):
                    # Reserve one provider slot even while the interactive queue is empty.
                    batch = db.execute(
                        "SELECT count(*) AS n FROM ops.run WHERE host_key=%s AND status='running' AND queue_key <> 'interactive'",
                        (run["host_key"],),
                    ).fetchone()["n"]
                    capacity_available = batch < max(0, capacity - 1)
                else:
                    capacity_available = True
                if tokens < 1 or host["running"] >= capacity or not capacity_available:
                    self._defer(db, run, job)
                    return None
                db.execute(
                    "UPDATE ops.host_budget SET tokens=%s,refilled_at=clock_timestamp(),running=running+1 WHERE host_key=%s",
                    (tokens - 1, run["host_key"]),
                )
            run = db.execute(
                "UPDATE ops.run SET status='running',lease_owner=%s,lease_expires_at=clock_timestamp()+make_interval(secs=>%s),heartbeat_at=clock_timestamp(),started_at=clock_timestamp() WHERE id=%s RETURNING *",
                (worker, min(300, processor["timeout_s"]), run["id"]),
            ).fetchone()
            self._event(db, run, "started", {"attempt": run["attempt"]})
            return Claim(run, processor, worker, job)

    @staticmethod
    def _defer(db, run, job):
        # Yield the front of the queue to other hosts/processors without
        # consuming a domain attempt. Both transports use the same due time.
        db.execute(
            "UPDATE ops.run SET run_after=clock_timestamp()+interval '0.1 seconds' WHERE id=%s",
            (run["id"],),
        )
        transport.defer(db, job)

    def _hold(self, db, run, reason, job):
        db.execute(
            "UPDATE ops.run SET status='held',hold_reason=%s WHERE id=%s",
            (reason, run["id"]),
        )
        transport.ack(db, job)
        self._event(db, run, "held", {"reason": reason})

    def _fenced(self, db, claim):
        self._lock(db, "tree:" + str(claim.run["root_run_id"]))
        row = db.execute(
            "SELECT *,clock_timestamp() AS clock FROM ops.run WHERE id=%s FOR UPDATE",
            (claim.run["id"],),
        ).fetchone()
        if (
            not row
            or row["status"] != "running"
            or row["lease_owner"] != claim.worker
            or row["cancel_requested"]
            or row["lease_expires_at"] <= row["clock"]
        ):
            raise LeaseLost("run lease expired, cancelled or replaced")
        return row

    def heartbeat(self, claim):
        with self.connection() as db, db.transaction():
            self._lock(db, "tree:" + str(claim.run["root_run_id"]))
            row = db.execute(
                "SELECT *,clock_timestamp() AS clock FROM ops.run WHERE id=%s FOR UPDATE",
                (claim.run["id"],),
            ).fetchone()
            if (
                row["status"] != "running"
                or row["lease_owner"] != claim.worker
                or row["lease_expires_at"] <= row["clock"]
            ):
                return False
            if row["cancel_requested"]:
                if self._hold_unresolved(db, row, claim.transport_job):
                    return False
                self._finish(db, row, "cancelled", claim.transport_job)
                self._event(db, row, "cancelled", {"by": "request"})
                self._settle_flow(db, row["root_run_id"])
                return False
            deadline = row["started_at"] + timedelta(
                seconds=claim.processor["timeout_s"]
            )
            if deadline <= row["clock"]:
                return False
            db.execute(
                "UPDATE ops.run SET heartbeat_at=clock_timestamp(),lease_expires_at=LEAST(%s,clock_timestamp()+make_interval(secs=>%s)) WHERE id=%s",
                (deadline, min(300, claim.processor["timeout_s"]), row["id"]),
            )
            transport.heartbeat(db, claim.transport_job)
            return True

    @contextmanager
    def publication(self, claim):
        """Fence handler database writes and the success transition in one transaction.

        The handler must call complete(connection=db) in this block. Computation,
        remote calls and immutable file staging happen before entering it.
        """
        with self.connection() as db, db.transaction():
            self._fenced(db, claim)
            yield db
            row = db.execute(
                "SELECT status FROM ops.run WHERE id=%s", (claim.run["id"],)
            ).fetchone()
            if row["status"] != "succeeded":
                raise LeaseLost(
                    "publication must include complete on the same transaction"
                )

    def complete(self, claim, result, *, connection=None, continuations=()):
        validate(result, claim.processor["result_schema"])
        if connection is None:
            with self.publication(claim) as db:
                return self.complete(
                    claim, result, connection=db, continuations=continuations
                )
        db = connection
        row = self._fenced(db, claim)
        self._finish(db, row, "succeeded", claim.transport_job, result=result)
        if continuations:
            ctx = JobContext(
                row["workspace_id"],
                row["request_id"],
                row["requested_by_user_id"],
                row["conversation_id"],
                row["agent_run_id"],
                row["turn_id"],
                row["root_run_id"],
            )
            for item in continuations:
                if item["processor_key"] not in claim.processor["continuations"]:
                    raise ValueError("undeclared continuation")
                self.submit(
                    item["processor_key"],
                    item["payload"],
                    item.get(
                        "priority_class",
                        next(k for k, v in PRIORITIES.items() if v == row["priority"]),
                    ),
                    row["id"],
                    context=ctx,
                    connection=db,
                    host_key=item.get("host_key"),
                    cost_estimate_micro_usd=item.get("cost_estimate_micro_usd", 0),
                )
        self._event(
            db,
            row,
            "succeeded",
            {k: result[k] for k in claim.processor["event_fields"] if k in result},
        )
        self._settle_flow(db, row["root_run_id"])

    def _finish(
        self, db, row, status, job=None, *, result=None, error_code=None, final=True
    ):
        db.execute(
            "UPDATE ops.run SET status=%s,result=%s,error_code=%s,final=%s,finished_at=clock_timestamp(),lease_owner=NULL,lease_expires_at=NULL WHERE id=%s",
            (
                status,
                Jsonb(result) if result is not None else None,
                error_code,
                final,
                row["id"],
            ),
        )
        if row["status"] == "running" and row["host_key"]:
            db.execute(
                "UPDATE ops.host_budget SET running=GREATEST(0,running-1) WHERE host_key=%s",
                (row["host_key"],),
            )
            if status == "succeeded":
                db.execute(
                    "UPDATE ops.host_budget SET consecutive_failures=0 WHERE host_key=%s",
                    (row["host_key"],),
                )
        if self.backend == "pgqueuer" and job is None:
            transport.discard_run(db, row["id"])
        else:
            transport.ack(db, job)

    def progress(self, claim, *, stage, done=None, total=None, unit=None):
        if stage not in {"fetching", "stored", "parsing", "ready"}:
            raise ValueError("unknown metadata stage")
        if any(x is not None and (type(x) is not int or x < 0) for x in (done, total)):
            raise ValueError("progress counters must be nonnegative integers")
        if unit not in {None, "pages", "bytes", "records", "items"}:
            raise ValueError("unknown progress unit")
        with self.connection() as db, db.transaction():
            row = self._fenced(db, claim)
            self._event(
                db,
                row,
                "progress",
                {
                    k: v
                    for k, v in {
                        "stage": stage,
                        "done": done,
                        "total": total,
                        "unit": unit,
                    }.items()
                    if v is not None
                },
            )

    def _retry_row(self, db, row, delay, *, root_override=None):
        columns = [
            "job_id",
            "processor_key",
            "root_run_id",
            "parent_run_id",
            "workspace_id",
            "requested_by_kind",
            "requested_by_user_id",
            "conversation_id",
            "agent_run_id",
            "turn_id",
            "request_id",
            "lane",
            "queue_key",
            "host_key",
            "priority",
            "idempotency_key",
            "payload",
            "max_attempts",
            "cost_estimate_micro_usd",
        ]
        values = {k: row[k] for k in columns}
        values["max_attempts"] = max(values["max_attempts"], row["attempt"] + 1)
        values.update(
            id=db.execute("SELECT uuidv7() AS id").fetchone()["id"],
            retry_of_run_id=row["id"],
            attempt=row["attempt"] + 1,
            final=False,
            trigger="retry",
            status="queued",
            run_after=db.execute("SELECT clock_timestamp() AS now").fetchone()["now"]
            + timedelta(seconds=delay),
        )
        is_flow = row["queue_key"] == "flow"
        if is_flow:
            values.update(
                root_run_id=values["id"],
                status="running",
                started_at=db.execute("SELECT clock_timestamp() AS now").fetchone()[
                    "now"
                ],
                checkpoint=row["checkpoint"],
            )
        elif root_override is not None:
            values.update(root_run_id=root_override, parent_run_id=root_override)
        # A root retry remains in the original root's group.
        retry = self._insert(db, values)
        if is_flow:
            failed = db.execute(
                "SELECT DISTINCT ON (idempotency_key) * FROM ops.run WHERE root_run_id=%s AND id<>%s AND final AND status IN ('failed','cancelled') ORDER BY idempotency_key,attempt DESC,queued_at DESC",
                (row["id"], row["id"]),
            ).fetchall()
            for child in failed:
                self._lock(db, "submit:" + child["idempotency_key"])
                active = db.execute(
                    "SELECT id FROM ops.run WHERE idempotency_key=%s AND status=ANY(%s)",
                    (child["idempotency_key"], list(ACTIVE)),
                ).fetchone()
                if not active:
                    attempt = self._retry_row(db, child, 0, root_override=retry["id"])
                    self._event(
                        db,
                        attempt,
                        "retry_scheduled",
                        {
                            "attempt": attempt["attempt"],
                            "after_s": 0,
                            "error_code": "flow_retry",
                        },
                    )
            self._settle_flow(db, retry["id"])
        else:
            self._enqueue(db, retry)
        return retry

    def _hold_unresolved(self, db, row, job=None):
        if not db.execute("SELECT ops.has_unresolved_model_attempt(%s) AS unresolved", (row['id'],)).fetchone()['unresolved']:
            return False
        if row['status'] == 'held' and row['error_code'] == 'unresolved_model_attempt':
            return True
        self._finish(db, row, 'held', job, error_code='unresolved_model_attempt', final=False)
        db.execute("UPDATE ops.run SET hold_reason='approval',finished_at=NULL WHERE id=%s", (row['id'],))
        self._event(db, row, 'held', {'reason':'approval'})
        return True

    def _fail(self, db, row, processor, error_code, retry_after=None, job=None):
        if self._hold_unresolved(db, row, job):
            return None
        allowed = error_code in processor["retryable_errors"] or error_code in {
            "lease_expired",
            "timeout",
        }
        retrying = (
            allowed
            and row["attempt"] < row["max_attempts"]
            and not row["cancel_requested"]
        )
        self._finish(
            db,
            row,
            "cancelled" if row["cancel_requested"] else "failed",
            job,
            error_code=error_code,
            final=not retrying,
        )
        if row["host_key"]:
            # Authentication and sustained upstream failures pause the shared host.
            db.execute(
                "UPDATE ops.host_budget SET consecutive_failures=consecutive_failures+1,paused_until=CASE WHEN consecutive_failures>=4 OR %s IN ('http_401','http_403') THEN clock_timestamp()+interval '1 hour' ELSE paused_until END,pause_reason=CASE WHEN consecutive_failures>=4 OR %s IN ('http_401','http_403') THEN 'circuit_open' ELSE pause_reason END WHERE host_key=%s",
                (error_code, error_code, row["host_key"]),
            )
        retry = (
            self._retry_row(
                db,
                row,
                0
                if error_code == "lease_expired"
                else retry_delay(row["attempt"], processor["backoff"], retry_after),
            )
            if retrying
            else None
        )
        self._event(
            db,
            row,
            "cancelled" if row["cancel_requested"] else "failed",
            {"by": "request"}
            if row["cancel_requested"]
            else {"error_code": error_code, "final": not retrying},
        )
        if retry:
            self._event(
                db,
                retry,
                "retry_scheduled",
                {
                    "attempt": retry["attempt"],
                    "after_s": max(
                        0, (retry["run_after"] - datetime.now(UTC)).total_seconds()
                    ),
                    "error_code": error_code,
                },
            )
        self._settle_flow(db, row["root_run_id"])
        return retry["id"] if retry else None

    def fail(self, claim, error_code, *, retry_after=None):
        if (
            not error_code
            or len(error_code) > 100
            or not all(c.isalnum() or c == "_" for c in error_code)
        ):
            raise ValueError("error code must be a metadata identifier")
        with self.connection() as db, db.transaction():
            row = self._fenced(db, claim)
            return self._fail(
                db, row, claim.processor, error_code, retry_after, claim.transport_job
            )

    def reap(self):
        count = 0
        with self.connection() as db:
            db.execute('SELECT ops.reap_model_reservations()')
            candidates = db.execute(
                "SELECT id,root_run_id FROM ops.run WHERE status='running' AND lease_expires_at < clock_timestamp() ORDER BY id"
            ).fetchall()
        for candidate in candidates:
            with self.connection() as db, db.transaction():
                self._lock(db, "tree:" + str(candidate["root_run_id"]))
                row = db.execute(
                    "SELECT * FROM ops.run WHERE id=%s AND status='running' AND lease_expires_at < clock_timestamp() FOR UPDATE SKIP LOCKED",
                    (candidate["id"],),
                ).fetchone()
                if row is None:
                    continue
                processor = self._processor(db, row["processor_key"])
                expired_timeout = row["started_at"] + timedelta(
                    seconds=processor["timeout_s"]
                ) <= datetime.now(UTC)
                self._fail(
                    db,
                    row,
                    processor,
                    "timeout" if expired_timeout else "lease_expired",
                )
                count += 1
        return count

    def events(self, context, after_seq=0, *, root_run_id=None, limit=1000):
        if after_seq < 0 or not 1 <= limit <= 10000:
            raise ValueError("invalid replay window")
        with self.connection() as db:
            return db.execute(
                "SELECT * FROM ops.run_event WHERE workspace_id=%s AND seq>%s AND (%s::uuid IS NULL OR conversation_id=%s) AND (%s::uuid IS NULL OR root_run_id=%s) ORDER BY seq LIMIT %s",
                (
                    context.workspace_id,
                    after_seq,
                    context.conversation_id,
                    context.conversation_id,
                    root_run_id,
                    root_run_id,
                    limit,
                ),
            ).fetchall()

    def wait(self, run_id, timeout_s, *, context):
        if timeout_s < 0:
            raise ValueError("negative timeout")
        deadline = time.monotonic() + timeout_s
        # Notifications are an optimization only; bounded polling repairs missed
        # wakeups and observes retry chains even after a process reconnects.
        while True:
            with self.connection() as db:
                row = self._scope(db, run_id, context)
                latest = db.execute(
                    "SELECT * FROM ops.run WHERE idempotency_key=%s ORDER BY attempt DESC,queued_at DESC LIMIT 1",
                    (row["idempotency_key"],),
                ).fetchone()
                if (
                    latest["status"] in TERMINAL
                    or latest["status"] == "held"
                    or time.monotonic() >= deadline
                ):
                    return {"status": latest["status"], "result": latest["result"]}
            time.sleep(min(0.1, max(0, deadline - time.monotonic())))

    @staticmethod
    def _audit(db, context, action, target, result):
        db.execute(
            "INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,reason,result) VALUES (%s,%s,%s,'run',%s,%s,%s,'explicit request',%s)",
            (
                context.workspace_id,
                context.user_id,
                action,
                str(target),
                context.request_id,
                Jsonb({}),
                Jsonb(result),
            ),
        )

    def retry(self, run_id, *, context):
        with self.connection() as db, db.transaction():
            root = self._scope(db, run_id, context)["root_run_id"]
            self._lock(db, "tree:" + str(root))
            row = self._scope(db, run_id, context, lock=True)
            if self._hold_unresolved(db, row):
                return row['id']
            self._lock(db, "admin:" + str(context.request_id))
            audit = db.execute(
                "SELECT * FROM ops.admin_action WHERE workspace_id=%s AND request_id=%s",
                (context.workspace_id, context.request_id),
            ).fetchone()
            if audit:
                if audit["action"] != "retry_run" or str(audit["target_id"]) != str(
                    run_id
                ):
                    raise ValueError("request id already used for another action")
                return UUID(audit["result"]["run_id"])
            self._lock(db, "submit:" + row["idempotency_key"])
            existing = db.execute(
                "SELECT id FROM ops.run WHERE idempotency_key=%s AND status=ANY(%s)",
                (row["idempotency_key"], list(ACTIVE)),
            ).fetchone()
            if existing:
                result = existing["id"]
            else:
                retry = self._retry_row(db, row, 0)
                result = retry["id"]
                self._event(
                    db,
                    retry,
                    "retry_scheduled",
                    {
                        "attempt": retry["attempt"],
                        "after_s": 0,
                        "error_code": "admin_retry",
                    },
                )
            self._audit(db, context, "retry_run", run_id, {"run_id": str(result)})
            return result

    def cancel(self, root_run_id, *, context):
        with self.connection() as db, db.transaction():
            self._lock(db, "tree:" + str(root_run_id))
            root = self._scope(db, root_run_id, context, lock=True)
            if root["root_run_id"] != root_run_id:
                raise ValueError("cancel requires a root run")
            self._lock(db, "admin:" + str(context.request_id))
            previous = db.execute(
                "SELECT action,target_id FROM ops.admin_action WHERE workspace_id=%s AND request_id=%s",
                (context.workspace_id, context.request_id),
            ).fetchone()
            if previous:
                if previous["action"] != "cancel_run" or str(
                    previous["target_id"]
                ) != str(root_run_id):
                    raise ValueError("request id already used for another action")
                return
            rows = db.execute(
                "SELECT * FROM ops.run WHERE root_run_id=%s ORDER BY id FOR UPDATE",
                (root_run_id,),
            ).fetchall()
            changed = []
            for row in rows:
                if row["status"] in ("queued", "held"):
                    if self._hold_unresolved(db, row):
                        db.execute("UPDATE ops.run SET cancel_requested=true WHERE id=%s", (row['id'],))
                        continue
                    db.execute(
                        "UPDATE ops.run SET status='cancelled',cancel_requested=true,final=true,finished_at=clock_timestamp() WHERE id=%s",
                        (row["id"],),
                    )
                    if self.backend == "pgqueuer":
                        transport.discard_run(db, row["id"])
                    changed.append(row)
                elif row["status"] == "running":
                    db.execute(
                        "UPDATE ops.run SET cancel_requested=true WHERE id=%s",
                        (row["id"],),
                    )
            for row in changed:
                self._event(db, row, "cancelled", {"by": "request"})
            self._audit(db, context, "cancel_run", root_run_id, {})
            self._settle_flow(db, root_run_id)

    def register_job(self, flow_key, job_key, processor_key, params):
        with self.connection() as db, db.transaction():
            self._processor(db, processor_key)
            flow = db.execute(
                "SELECT id FROM ops.flow WHERE flow_key=%s AND enabled", (flow_key,)
            ).fetchone()
            if not flow:
                raise ValueError("unknown or disabled flow")
            self._lock(db, "job:" + flow_key + ":" + job_key)
            existing = db.execute(
                "SELECT * FROM ops.job WHERE flow_id=%s AND job_key=%s",
                (flow["id"], job_key),
            ).fetchone()
            if existing:
                if (
                    existing["processor_key"] != processor_key
                    or existing["params"] != params
                ):
                    raise ValueError("job definition is immutable")
                return existing["id"]
            return db.execute(
                "INSERT INTO ops.job(flow_id,job_key,processor_key,params) VALUES (%s,%s,%s,%s) RETURNING id",
                (flow["id"], job_key, processor_key, Jsonb(params)),
            ).fetchone()["id"]

    def launch(
        self,
        flow_key,
        job_key=None,
        params=None,
        trigger="manual",
        requested_by="system",
        conversation_id=None,
        turn_id=None,
        *,
        context,
    ):
        if conversation_id not in (None, context.conversation_id) or turn_id not in (
            None,
            context.turn_id,
        ):
            raise ScopeError("launch attribution must match context")
        with self.connection() as db, db.transaction():
            identity = {
                "flow_key": flow_key,
                "job_key": job_key,
                "params": params or {},
            }
            key = (
                "launch:"
                + hashlib.sha256(
                    json.dumps(
                        [
                            str(context.workspace_id),
                            str(context.conversation_id),
                            identity,
                        ],
                        sort_keys=True,
                    ).encode()
                ).hexdigest()
            )
            self._lock(db, key)
            previous = db.execute(
                "SELECT payload FROM ops.run WHERE workspace_id=%s AND checkpoint->>'request_id'=%s",
                (context.workspace_id, str(context.request_id)),
            ).fetchone()
            if previous and previous["payload"] != identity:
                raise ValueError("request id reused for a different launch")
            existing = db.execute(
                "SELECT id,payload FROM ops.run WHERE idempotency_key=%s AND status=ANY(%s)",
                (key, list(ACTIVE)),
            ).fetchone()
            if existing:
                if existing["payload"] != identity:
                    raise ValueError("request id reused for a different launch")
                return existing["id"]
            jobs = db.execute(
                "SELECT j.*,p.priority_class,p.lane FROM ops.job j JOIN ops.flow f ON f.id=j.flow_id JOIN ops.processor p ON p.processor_key=j.processor_key WHERE f.flow_key=%s AND f.enabled AND j.enabled AND (%s::text IS NULL OR j.job_key=%s) ORDER BY j.job_key",
                (flow_key, job_key, job_key),
            ).fetchall()
            if not jobs:
                raise ValueError("flow has no enabled jobs")
            root_id = db.execute("SELECT uuidv7() AS id").fetchone()["id"]
            root = self._insert(
                db,
                {
                    "id": root_id,
                    "job_id": jobs[0]["id"],
                    "processor_key": jobs[0]["processor_key"],
                    "root_run_id": root_id,
                    "parent_run_id": None,
                    "retry_of_run_id": None,
                    "attempt": 1,
                    "final": False,
                    "workspace_id": context.workspace_id,
                    "trigger": trigger,
                    "requested_by_kind": requested_by,
                    "requested_by_user_id": context.user_id,
                    "conversation_id": context.conversation_id,
                    "agent_run_id": context.agent_run_id,
                    "turn_id": context.turn_id,
                    "request_id": context.request_id,
                    "lane": jobs[0]["lane"],
                    "queue_key": "flow",
                    "priority": PRIORITIES[jobs[0]["priority_class"]],
                    "idempotency_key": key,
                    "payload": identity,
                    "checkpoint": {"request_id": str(context.request_id)},
                    "status": "running",
                    "max_attempts": 1,
                    "cost_estimate_micro_usd": 0,
                    "started_at": db.execute(
                        "SELECT clock_timestamp() AS now"
                    ).fetchone()["now"],
                },
            )
            for job in jobs:
                self.submit(
                    job["processor_key"],
                    job["params"] | (params or {}),
                    job["priority_class"],
                    root_id,
                    context=context,
                    connection=db,
                    job_id=job["id"],
                    trigger=trigger,
                    requested_by=requested_by,
                )
            self._event(db, root, "started", {"attempt": 1})
            self._settle_flow(db, root_id)
            return root_id

    def _settle_flow(self, db, root_id):
        root = db.execute(
            "SELECT * FROM ops.run WHERE id=%s AND queue_key='flow'", (root_id,)
        ).fetchone()
        if not root or root["status"] in TERMINAL:
            return
        rows = db.execute(
            "SELECT status,final FROM ops.run WHERE root_run_id=%s AND id<>%s",
            (root_id, root_id),
        ).fetchall()
        if any(r["status"] in ("queued", "held", "running") for r in rows):
            return
        status = (
            "cancelled"
            if root["cancel_requested"]
            else "failed"
            if any(r["status"] == "failed" and r["final"] for r in rows)
            else "succeeded"
        )
        changed = db.execute(
            "UPDATE ops.run SET status=%s,final=true,finished_at=clock_timestamp(),result='{}' WHERE id=%s AND status='running' RETURNING *",
            (status, root_id),
        ).fetchone()
        if changed:
            self._event(
                db,
                root,
                status,
                {}
                if status == "succeeded"
                else {"by": "request"}
                if status == "cancelled"
                else {"error_code": "child_failed", "final": True},
            )

    def release_held(self):
        count = 0
        with self.connection() as db, db.transaction():
            rows = db.execute(
                "SELECT * FROM ops.run WHERE status='held' AND NOT cancel_requested ORDER BY id FOR UPDATE SKIP LOCKED"
            ).fetchall()
            for row in rows:
                processor = self._processor(db, row["processor_key"])
                if row["hold_reason"] == "budget":
                    room = (
                        self.budget(processor["model_role_label"])
                        if self.budget
                        else None
                    )
                    ready = bool(
                        room
                        and room["state"] != "off"
                        and room["calls_left_today"] > 0
                        and (
                            room["money_left"] is None
                            or room["money_left"] >= row["cost_estimate_micro_usd"]
                        )
                    )
                elif row["hold_reason"] in ("host_paused", "circuit_open"):
                    host = db.execute(
                        "SELECT paused_until FROM ops.host_budget WHERE host_key=%s",
                        (row["host_key"],),
                    ).fetchone()
                    ready = bool(
                        host
                        and (
                            host["paused_until"] is None
                            or host["paused_until"] <= datetime.now(UTC)
                        )
                    )
                else:
                    ready = False  # Approval never resumes implicitly.
                if ready:
                    db.execute(
                        "UPDATE ops.run SET status='queued',hold_reason=NULL,run_after=clock_timestamp() WHERE id=%s",
                        (row["id"],),
                    )
                    row["run_after"] = datetime.now(UTC)
                    self._enqueue(db, row)
                    self._event(
                        db,
                        row,
                        "queued",
                        {
                            "processor_key": row["processor_key"],
                            "priority_class": next(
                                k for k, v in PRIORITIES.items() if v == row["priority"]
                            ),
                        },
                    )
                    count += 1
        return count
