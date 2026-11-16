"""Canonical publication client. SQL owns clocks, validation and atomicity.

The caller owns the psycopg connection and transaction: these methods neither
commit nor roll back. No provider calls, model calls, or connection credentials.
"""

from collections.abc import Mapping
from datetime import date, datetime
from decimal import Decimal
from uuid import UUID


def encode_payload(value):
    """Make exact JSON transport values without mutating the caller's input."""
    if isinstance(value, float):
        raise ValueError("Binary floats are not canonical decimal inputs")
    if isinstance(value, Decimal):
        if not value.is_finite():
            raise ValueError("Canonical decimals must be finite")
        return str(value)
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Mapping):
        return {key: encode_payload(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [encode_payload(item) for item in value]
    return value


class CanonicalWriter:
    """Thin bound-parameter calls to T's canonical SQL API (psycopg 3)."""

    def __init__(self, connection):
        self.connection = connection

    @staticmethod
    def _json(value):
        from psycopg.types.json import Jsonb

        return Jsonb(encode_payload(value))

    def _one(self, query, params):
        from psycopg.rows import tuple_row

        with self.connection.cursor(row_factory=tuple_row) as cursor:
            cursor.execute(query, params)
            return cursor.fetchone()[0]

    def create_dataset(self, value):
        return self._one("SELECT core.create_dataset(%s)", (self._json(value),))

    def create_series(self, value):
        return self._one("SELECT stats.create_series(%s)", (self._json(value),))

    def register_edition(self, value):
        return self._one("SELECT core.register_edition(%s)", (self._json(value),))

    def start_reading(
        self,
        edition_id,
        processor_key,
        processor_version,
        config_digest,
        *,
        role="primary",
        run_id=None,
        reason="initial",
    ):
        return self._one(
            "SELECT core.start_reading(%s,%s,%s,%s,%s,%s,%s)",
            (
                edition_id,
                processor_key,
                processor_version,
                config_digest,
                role,
                run_id,
                reason,
            ),
        )

    def publish_reading(self, reading_id, rows):
        if not rows.get("input_manifest_sha"):
            raise ValueError("INPUT_MANIFEST_REQUIRED")
        # JSONB limits the sum of elements in a single container to 256 MiB.
        # SQL converts each typed row separately while publishing atomically.
        from psycopg.types.json import Json

        return self._one(
            "SELECT to_jsonb(core.publish_reading_json(%s,%s))",
            (reading_id, Json(encode_payload(rows))),
        )

    def finish_reading(self, reading_id, status, counters=None):
        return self._one(
            "SELECT to_jsonb(core.finish_reading(%s,%s,%s))",
            (reading_id, status, self._json({} if counters is None else counters)),
        )

    def append_search(self, reading_id, rows):
        return self._one(
            "SELECT doc.append_search(%s,%s)", (reading_id, self._json(rows))
        )

    def observations_at(
        self,
        series_ids,
        *,
        source_asof=None,
        system_asof=None,
        source_time_basis="captured",
    ):
        # Fetch native numeric columns: JSON decoding would turn them into floats.
        from psycopg.rows import dict_row

        with self.connection.cursor(row_factory=dict_row) as cursor:
            cursor.execute(
                """SELECT * FROM stats.observations_at(
                %s,coalesce(%s::timestamptz,statement_timestamp()),
                coalesce(%s::timestamptz,statement_timestamp()),%s)""",
                (series_ids, source_asof, system_asof, source_time_basis),
            )
            return cursor.fetchall()
