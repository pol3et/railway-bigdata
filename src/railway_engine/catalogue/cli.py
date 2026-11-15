"""Explicit catalogue validation, acceptance and bounded read commands."""

import argparse
import json
import os
import sys

import psycopg

from . import Catalogue, CatalogueError, accept_reference, validate_reference


def main(argv=None):
    parser = argparse.ArgumentParser(prog="railway-engine catalogue")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser(
        "validate", help="Validate all curated bindings against published native series"
    )
    accept = commands.add_parser(
        "accept", help="Project-lead acceptance; appends versions and an audit record"
    )
    for name in ("actor-id", "workspace-id", "request-id", "reason"):
        accept.add_argument("--" + name, required=True)
    search = commands.add_parser("search")
    search.add_argument("query")
    search.add_argument(
        "--kind", choices=["metrics", "bindings", "dimensions"], default="metrics"
    )
    search.add_argument("--limit", type=int, default=10)
    args = parser.parse_args(argv)
    variable = {
        "validate": "RAIL_ADMIN_RO_DATABASE_URL",
        "accept": "RAIL_MIGRATOR_DATABASE_URL",
        "search": "RAIL_EVIDENCE_DATABASE_URL",
    }[args.command]
    url = os.environ.get(variable)
    if not url:
        print(variable + " is required", file=sys.stderr)
        return 2
    try:
        with psycopg.connect(url) as db:
            if args.command == "validate":
                result = validate_reference(db)
            elif args.command == "accept":
                result = accept_reference(
                    db,
                    actor_id=args.actor_id,
                    workspace_id=args.workspace_id,
                    request_id=args.request_id,
                    reason=args.reason,
                )
            else:
                result = Catalogue.from_connection(db).search(
                    query=args.query, kind=args.kind, limit=args.limit
                )
        print(json.dumps(result, ensure_ascii=False, sort_keys=True))
        return 0 if result.get("ok", True) else 1
    except CatalogueError as exc:
        print(
            json.dumps(
                {
                    "ok": False,
                    "code": exc.code,
                    "message": str(exc),
                    "candidates": exc.candidates,
                }
            ),
            file=sys.stderr,
        )
    except ValueError as exc:
        print(
            json.dumps({"ok": False, "code": "VALIDATION_FAILED", "message": str(exc)}),
            file=sys.stderr,
        )
    except psycopg.Error:
        # Driver messages can contain connection strings. Do not print them.
        print(
            json.dumps({"ok": False, "code": "DATABASE_UNAVAILABLE_OR_UNAUTHORIZED"}),
            file=sys.stderr,
        )
    return 2
