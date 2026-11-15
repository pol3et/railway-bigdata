"""Audited CLI, reached through P's component loader or python -m railway_engine.review."""

import argparse
import json
import os
import sys
from pathlib import Path

import psycopg
from jsonschema import ValidationError

from . import Review, canonical


def read_json(path):
    path = Path(path)
    if path.stat().st_size > 20 * 1024 * 1024:
        raise ValueError("review file exceeds 20 MiB")
    return json.loads(path.read_text())


def main(argv=None):
    parser = argparse.ArgumentParser(prog="railway-engine component review")
    sub = parser.add_subparsers(dest="command", required=True)
    bundle = sub.add_parser("bundle")
    bundle.add_argument("--list", required=True)
    bundle.add_argument("--output")
    intake = sub.add_parser("import")
    intake.add_argument("--return", dest="return_file", required=True)
    args = parser.parse_args(argv)
    required = ["RAIL_DATABASE_URL", "RAIL_USER_ID", "RAIL_WORKSPACE_ID"]
    if any(not os.environ.get(k) for k in required):
        print("required environment: " + ", ".join(required), file=sys.stderr)
        return 78
    try:
        with psycopg.connect(os.environ["RAIL_DATABASE_URL"]) as db:
            api = Review(
                db,
                actor_id=os.environ["RAIL_USER_ID"],
                workspace_id=os.environ["RAIL_WORKSPACE_ID"],
            )
            if args.command == "import":
                result = api.import_return(read_json(args.return_file))
            else:
                request = read_json(args.list)
                if set(request) - {"items", "item_ids", "assignee", "mode", "pool"} or (
                    "items" in request
                ) == ("item_ids" in request):
                    raise ValueError("reviewed list needs either items or item_ids")
                ids = request.get("item_ids")
                if ids is None:
                    ids = [api.create_item(**item) for item in request["items"]]
                result = api.bundle(
                    ids,
                    assignee=request["assignee"],
                    mode=request["mode"],
                    pool=request.get("pool", "dev"),
                )
            encoded = canonical(result) + "\n"
            if args.command == "bundle" and args.output:
                # A failed export rolls back issuance; never overwrite an issued file.
                with Path(args.output).open("x", encoding="utf-8") as output:
                    output.write(encoded)
            else:
                print(encoded, end="")
        return 0
    except (ValueError, KeyError, OSError, ValidationError, psycopg.Error) as exc:
        # Do not echo a DSN, source body, personal note or raw driver diagnostic.
        print(
            json.dumps(
                {"error": "review_request_rejected", "type": type(exc).__name__}
            ),
            file=sys.stderr,
        )
        return 2
