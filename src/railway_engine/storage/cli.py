"""P can route `railway_engine storage` to main without editing this component."""

import argparse
import json
import os

import psycopg

from .store import Storage


def configured_storage():
    return Storage(
        os.environ["RAIL_RAW_ROOT"],
        psycopg.connect(os.environ["RAIL_DATABASE_URL"], autocommit=True),
    )


def main(argv=None):
    parser = argparse.ArgumentParser(prog="railway_engine storage")
    commands = parser.add_subparsers(dest="command", required=True)
    cleanup = commands.add_parser("cleanup")
    cleanup.add_argument(
        "--class",
        dest="retention_class",
        choices=["original", "unique_derived", "regenerable"],
        required=True,
    )
    modes = cleanup.add_mutually_exclusive_group()
    modes.add_argument("--dry-run", action="store_true")
    modes.add_argument("--apply", action="store_true")
    cleanup.add_argument("--before")
    cleanup.add_argument("--force", action="store_true")
    cleanup.add_argument("--reason")
    args = parser.parse_args(argv)
    if args.force and not (args.reason or "").strip():
        parser.error("--force requires --reason")
    store = configured_storage()
    try:
        result = store.cleanup(
            {
                "retention_class": args.retention_class,
                "before": args.before,
                "dry_run": not args.apply,
                "force": args.force,
                "reason": args.reason,
                "actor_context": {
                    "workspace_id": os.environ["RAIL_WORKSPACE_ID"],
                    "user_id": os.environ.get("RAIL_USER_ID"),
                },
            }
        )
        print(json.dumps(result, sort_keys=True))
        return 1 if result["failures"] else 0
    finally:
        store.db.close()
