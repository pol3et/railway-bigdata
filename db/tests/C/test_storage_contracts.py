"""Compare the frozen table inventory with the real wave-zero PostgreSQL schema."""

import json
from pathlib import Path

import psycopg
import pytest

from infra.containers.test_support import migrated_test_database

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="module")
def storage():
    with migrated_test_database(
        {"DA", "DB", "DC", "J"}, "postgresql://postgres@127.0.0.1:55430/postgres"
    ) as url, psycopg.connect(url) as conn:
        yield conn


def test_table_keys_and_writer_columns_match_storage(storage):
    manifest = json.loads((ROOT / "contracts/migrations.json").read_text())
    tables = json.loads((ROOT / "contracts/table-keys.json").read_text())["tables"]
    definitions = json.loads((ROOT / "contracts/schema/writers.schema.json").read_text())["$defs"]
    actual = {row[0] for row in storage.execute(
        "SELECT schemaname||'.'||tablename FROM pg_tables WHERE schemaname=ANY(%s)",
        (list(manifest["schema_table_counts"]),))}
    assert actual == {entry["table"] for entry in tables}
    applied = {row[0] for row in storage.execute("SELECT file FROM rail_migrations.applied")}
    mismatches = []
    for entry in tables:
        table = entry["table"]
        fields = set(definitions[table]["properties"])
        # Explicit stage reservations only; never ignore an unexplained column.
        for column, migration in entry.get("column_migrations", {}).items():
            if migration not in applied:
                fields.remove(column)
        fields.update(entry.get("storage_only_columns", []))
        if entry["record_kind"]:
            fields.add(entry.get("record_kind_column", "kind"))
        columns = {row[0] for row in storage.execute(
            "SELECT attname FROM pg_attribute WHERE attrelid=%s::regclass "
            "AND attnum>0 AND NOT attisdropped", (table,))}
        if columns != fields:
            mismatches.append(f"{table}: contract-only={sorted(fields-columns)}, storage-only={sorted(columns-fields)}")
        keys = [row[0] for row in storage.execute(
            "SELECT array_agg(a.attname ORDER BY k.ord) FROM pg_constraint c "
            "CROSS JOIN LATERAL unnest(c.conkey) WITH ORDINALITY k(attnum,ord) "
            "JOIN pg_attribute a ON a.attrelid=c.conrelid AND a.attnum=k.attnum "
            "WHERE c.conrelid=%s::regclass AND c.contype IN ('p','u') GROUP BY c.oid", (table,))]
        if entry["key"] not in keys:
            mismatches.append(f"{table}: scoped key {entry['key']} absent from {keys}")
    assert not mismatches, "\n".join(mismatches)


def test_typed_record_keys_reference_the_envelope(storage):
    tables = json.loads((ROOT / "contracts/table-keys.json").read_text())["tables"]
    for entry in tables:
        if not entry["record_kind"]:
            continue
        column = entry.get("record_kind_column", "kind")
        constraints = [row[0] for row in storage.execute(
            "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid=%s::regclass", (entry["table"],))]
        assert any(f"FOREIGN KEY (id, {column}) REFERENCES core.record(id, kind)" in value for value in constraints), entry["table"]
        assert any(f"{column} = '{entry['record_kind']}'::text" in value for value in constraints), entry["table"]
