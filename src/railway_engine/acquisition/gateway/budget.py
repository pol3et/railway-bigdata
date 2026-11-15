"""Shared database token buckets with connection-scoped HTTP capacity leases."""

from contextlib import contextmanager
from decimal import Decimal

import psycopg
from psycopg.rows import dict_row

from .http import FetchError


class HostBudget:
    def __init__(self, dsn):
        self.dsn = dsn

    @contextmanager
    def acquire(self, host):
        # Session locks release on process death. The J runner uses the same
        # tokens/pause row; gateway jobs omit a claim-level host reservation to
        # avoid charging a token twice and to charge redirects/images separately.
        with psycopg.connect(self.dsn, autocommit=True, row_factory=dict_row) as db:
            slot = None
            try:
                with db.transaction():
                    policy = db.execute(
                        "SELECT politeness FROM acq.host_policy WHERE host=%s ORDER BY valid_from DESC LIMIT 1",
                        (host,),
                    ).fetchone()
                    p = policy["politeness"] if policy else {}
                    rate, cap = p.get("rate_per_min", 60), p.get("max_concurrent", 2)
                    burst = p.get("burst", max(1, rate))
                    db.execute(
                        "INSERT INTO ops.host_budget(host_key,rate_per_min,burst,max_concurrent,tokens) VALUES (%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING",
                        (host, rate, burst, cap, burst),
                    )
                    r = db.execute(
                        "SELECT *,clock_timestamp() AS clock FROM ops.host_budget WHERE host_key=%s FOR UPDATE",
                        (host,),
                    ).fetchone()
                    if r["paused_until"] and r["paused_until"] > r["clock"]:
                        raise FetchError(
                            "HOST_PAUSED",
                            retry_after_s=(
                                r["paused_until"] - r["clock"]
                            ).total_seconds(),
                        )
                    tokens = min(
                        r["burst"],
                        r["tokens"]
                        + Decimal(
                            str(max(0, (r["clock"] - r["refilled_at"]).total_seconds()))
                        )
                        * r["rate_per_min"]
                        / 60,
                    )
                    if tokens < 1:
                        raise FetchError(
                            "HOST_BUSY",
                            retry_after_s=float((1 - tokens) * 60 / r["rate_per_min"]),
                        )
                    for i in range(max(0, r["max_concurrent"] - r["running"])):
                        key = f"http-capacity:{host}:{i}"
                        if db.execute(
                            "SELECT pg_try_advisory_lock(hashtextextended(%s,0)) AS ok",
                            (key,),
                        ).fetchone()["ok"]:
                            slot = key
                            break
                    if slot is None:
                        raise FetchError("HOST_BUSY", retry_after_s=1)
                    db.execute(
                        "UPDATE ops.host_budget SET tokens=%s,refilled_at=clock_timestamp() WHERE host_key=%s",
                        (tokens - 1, host),
                    )
                yield
            finally:
                if slot:
                    db.execute(
                        "SELECT pg_advisory_unlock(hashtextextended(%s,0))", (slot,)
                    )

    def pause(self, host, seconds, reason):
        with psycopg.connect(self.dsn, autocommit=True) as db:
            db.execute(
                "UPDATE ops.host_budget SET paused_until=greatest(coalesce(paused_until,clock_timestamp()),clock_timestamp()+make_interval(secs=>%s)),pause_reason=%s WHERE host_key=%s",
                (max(0, seconds), reason, host),
            )
