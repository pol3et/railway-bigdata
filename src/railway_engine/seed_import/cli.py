"""Synchronous, offline import command loaded by P's component dispatcher."""

import argparse
import json
import os
import sys
from pathlib import Path

import psycopg

from railway_engine.storage import Storage

from . import import_seed, prepare, verify_handoff


def main(argv=None):
    parser = argparse.ArgumentParser(prog="railway-engine seed_import")
    sub = parser.add_subparsers(dest="command", required=True)
    imp = sub.add_parser("import")
    imp.add_argument("--manifest", type=Path, required=True)
    imp.add_argument(
        "--out", type=Path, default=Path("output/seed-import/accounting.json")
    )
    imp.add_argument("--verify-only", action="store_true")
    imp.add_argument("--handoff", type=Path)
    imp.add_argument("--handoff-sha256")
    args = parser.parse_args(argv)
    try:
        prepared = prepare(args.manifest)
        if bool(args.handoff) != bool(args.handoff_sha256):
            raise ValueError("--handoff and --handoff-sha256 must be supplied together")
        handoff = (
            verify_handoff(args.handoff, args.handoff_sha256) if args.handoff else None
        )
        if args.verify_only:
            result = {
                "manifest_sha": prepared.manifest_sha,
                "published": False,
                "accounting": prepared.accounting,
                "observation_count": len(prepared.observations),
                "relation_count": len(prepared.relations),
                "handoff_sha": handoff["sha256"] if handoff else None,
            }
        else:
            url = os.environ.get("RAIL_MIGRATOR_DATABASE_URL")
            root = os.environ.get("RAIL_RAW_ROOT")
            if not url or not root:
                raise ValueError(
                    "RAIL_MIGRATOR_DATABASE_URL and RAIL_RAW_ROOT are required"
                )
            with psycopg.connect(url) as connection:
                result = import_seed(
                    connection, Storage(root, connection), prepared, handoff=handoff
                )
        args.out.parent.mkdir(parents=True, exist_ok=True)
        # A receipt is durable in the database even if writing this projection fails.
        args.out.write_text(
            json.dumps(result, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
        )
        print(
            json.dumps(
                {
                    "manifest_sha": result["manifest_sha"],
                    "accounted": len(result["accounting"]),
                    "observations": result["observation_count"],
                    "out": str(args.out),
                },
                sort_keys=True,
            )
        )
        return 0
    except (OSError, ValueError, psycopg.Error) as exc:
        # Database errors/OS paths can contain connection details; never echo them.
        print(
            str(exc)
            if isinstance(exc, ValueError)
            else "Import failed; verify database privileges, migrations, source files and external storage",
            file=sys.stderr,
        )
        return 2
