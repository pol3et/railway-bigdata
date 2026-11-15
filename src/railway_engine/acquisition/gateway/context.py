"""The frozen acquisition Ctx, backed by J's immutable run attribution."""

import json
import logging
from datetime import UTC, datetime

from psycopg.types.json import Jsonb

from railway_engine.jobs import LeaseLost


class Checkpoint:
    def __init__(self, handler):
        self.handler = handler

    def load(self):
        with self.handler.jobs.connection() as db:
            row = db.execute(
                "SELECT checkpoint FROM ops.run WHERE id=%s",
                (self.handler.claim.run["id"],),
            ).fetchone()
            return row["checkpoint"]

    def save(self, value):
        if not isinstance(value, dict) or len(json.dumps(value).encode()) > 65536:
            raise ValueError("Checkpoint must be a bounded metadata object")
        claim = self.handler.claim
        with self.handler.jobs.connection() as db:
            row = db.execute(
                """UPDATE ops.run SET checkpoint=%s WHERE id=%s AND status='running'
                AND lease_owner=%s AND lease_expires_at>clock_timestamp() AND NOT cancel_requested RETURNING id""",
                (Jsonb(value), claim.run["id"], claim.worker),
            ).fetchone()
            if row is None:
                raise LeaseLost("Checkpoint lease expired")


class AcquisitionContext:
    def __init__(self, handler, gateway_factory):
        self.handler, self.gateway_factory = handler, gateway_factory
        self._gateway = None
        self.checkpoint = Checkpoint(handler)
        self.log = logging.getLogger("railway_engine.acquisition")

    @property
    def http(self):
        if self._gateway is None:
            self._gateway = self.gateway_factory(self.handler)
        return self._gateway

    @property
    def store(self):
        return self.http.store

    @staticmethod
    def clock():
        return datetime.now(UTC)

    def close(self):
        if self._gateway is not None:
            self._gateway.db.close()
