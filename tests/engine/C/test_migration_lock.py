"""Merged migrations are append-only: existing databases replay them by position and checksum.

contracts/migrations.lock.json records every merged migration in applied order with
its file hash. The manifest must start with exactly that sequence and the files must
be unchanged. New migrations are appended to the manifest and then to the lock.
"""
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _load(name):
    return json.loads((ROOT / "contracts" / name).read_text())


def test_manifest_starts_with_the_locked_applied_order():
    locked = [m["file"] for m in _load("migrations.lock.json")["migrations"]]
    manifest = [m["file"] for m in _load("migrations.json")["migrations"]]
    assert manifest[: len(locked)] == locked, (
        "Merged migrations were reordered or removed. Existing databases (demo, review) "
        "reject this. Append new migrations after the locked prefix instead."
    )


def test_locked_migration_files_are_unchanged():
    changed = [
        m["file"]
        for m in _load("migrations.lock.json")["migrations"]
        if hashlib.sha256((ROOT / "db/migrations" / m["file"]).read_bytes()).hexdigest() != m["sha256"]
    ]
    assert not changed, f"Merged migration files were edited: {changed}. Add a new migration instead."
