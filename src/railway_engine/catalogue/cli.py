"""Explicit catalogue validation, acceptance and bounded read commands."""

import argparse
import json
import os
import sys
from pathlib import Path

from jsonschema import ValidationError

import psycopg

from . import Catalogue, CatalogueError, accept_reference, validate_reference
from .reference import import_reference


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
    proposal = commands.add_parser("import-proposal", help="Import and validate missing shipped reference proposals; no acceptance")
    for name in ("actor-id", "workspace-id", "request-id", "reason"):
        proposal.add_argument("--" + name, required=True)
    search = commands.add_parser("search")
    search.add_argument("query")
    search.add_argument(
        "--kind", choices=["metrics", "bindings", "dimensions"], default="metrics"
    )
    search.add_argument("--limit", type=int, default=10)
    lookup = commands.add_parser('lookup', help='Inspect agentic tools against a frozen catalogue JSON snapshot')
    lookup.add_argument('--snapshot', type=Path, required=True)
    lookup.add_argument('--tool', choices=['catalogue_search', 'catalogue_coverage'], required=True)
    lookup.add_argument('--arguments', required=True, help='Strict model arguments as JSON')
    args = parser.parse_args(argv)
    if args.command == 'lookup':
        from railway_engine.calculations.contracts import validator
        from .lookup import CatalogueLookup
        try:
            arguments = json.loads(args.arguments)
            validator(f'tools/{args.tool}.model.schema.json').validate(arguments)
            catalogue = CatalogueLookup(json.loads(args.snapshot.read_text()))
            result = (dict(results=[item | {'candidates': catalogue.catalogue_search(**item)}
                for item in arguments['lookups']]) if args.tool == 'catalogue_search'
                else catalogue.catalogue_coverage(**arguments))
            print(json.dumps(result, ensure_ascii=False, sort_keys=True))
            return 0
        except (ValueError, ValidationError, OSError, KeyError):
            print(json.dumps({'ok': False, 'code': 'INVALID_LOOKUP_REQUEST'}), file=sys.stderr)
            return 2
    variable = {
        "validate": "RAIL_ADMIN_RO_DATABASE_URL",
        "accept": "RAIL_MIGRATOR_DATABASE_URL",
        "import-proposal": "RAIL_MIGRATOR_DATABASE_URL",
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
            elif args.command in ("accept", "import-proposal"):
                result = (accept_reference if args.command == "accept" else import_reference)(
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
