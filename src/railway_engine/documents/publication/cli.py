"""Audit retained lineage; attach only operator-supplied, hash-verified mappings."""

import argparse
import json
import os
from pathlib import Path
import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from railway_engine.storage import Storage
from railway_engine.storage.manifests import ManifestStore


def audit(connection):
    with connection.cursor(row_factory=dict_row) as cur:
        rows = cur.execute(
            "SELECT id,status,input_manifest_sha FROM core.reading ORDER BY id"
        ).fetchall()
    return dict(
        proven_published=[
            str(r["id"])
            for r in rows
            if r["status"] == "published" and r["input_manifest_sha"]
        ],
        unproven_published=[
            str(r["id"])
            for r in rows
            if r["status"] == "published" and not r["input_manifest_sha"]
        ],
        running_without_inputs=[
            str(r["id"])
            for r in rows
            if r["status"] == "running" and not r["input_manifest_sha"]
        ],
        policy="Unproven historical readings are excluded from new tasks; saved citations are retained. Supply proven mappings or replay retained inputs; never infer missing inputs.",
    )


def backfill(connection, storage, mapping, *, apply, context, reason):
    if not reason.strip():
        raise ValueError("A backfill reason is required")
    if not isinstance(mapping, list) or len(mapping) > 100000:
        raise ValueError("Invalid mapping bound")
    checked = []
    with connection.transaction():
        for entry in mapping:
            if set(entry) != {"reading_id", "input_manifest_sha"}:
                raise ValueError("Only explicit input manifest mappings are accepted")
            ManifestStore(connection, storage).verify(entry["input_manifest_sha"])
            with connection.cursor(row_factory=dict_row) as cur:
                row = cur.execute(
                    "SELECT status,input_manifest_sha FROM core.reading WHERE id=%s",
                    (entry["reading_id"],),
                ).fetchone()
            if (
                not row
                or row["status"] != "published"
                or row["input_manifest_sha"] is not None
            ):
                raise ValueError("Reading is not an unproven historical publication")
            # Execute the real authorization, recipe and source checks even in dry-run.
            with connection.transaction(force_rollback=not apply):
                connection.execute(
                    "SELECT core.attach_legacy_inputs(%s,%s,%s)",
                    (
                        Jsonb(dict(context, reason=reason)),
                        entry["reading_id"],
                        entry["input_manifest_sha"],
                    ),
                )
            checked.append(dict(entry, attached=apply))
    return dict(apply=apply, mappings=checked)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="railway-engine documents.publication")
    sub = parser.add_subparsers(dest="command", required=True)
    a = sub.add_parser("audit")
    a.add_argument("--output", type=Path, required=True)
    b = sub.add_parser("backfill")
    b.add_argument("--mapping", type=Path, required=True)
    b.add_argument("--reason", required=True)
    b.add_argument("--output", type=Path, required=True)
    mode = b.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    with psycopg.connect(os.environ["RAIL_DATABASE_URL"]) as connection:
        if args.command == "audit":
            result = audit(connection)
        else:
            result = backfill(
                connection,
                Storage(os.environ["RAIL_RAW_ROOT"], connection),
                json.loads(args.mapping.read_text()),
                apply=args.apply,
                context=dict(
                    workspace_id=os.environ["RAIL_WORKSPACE_ID"],
                    user_id=os.environ.get("RAIL_USER_ID"),
                ),
                reason=args.reason,
            )
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({"output": str(args.output), "command": args.command}))
    return 0
