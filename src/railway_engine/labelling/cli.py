"""Prepare reviewed assignments without model calls; append development snapshots."""

import argparse
import json
import os
import sys
from pathlib import Path

import psycopg
from jsonschema import ValidationError

from railway_engine.review import Review, canonical
from railway_engine.review.cli import read_json

from . import Prompt, learn, prepare, prepare_audit


def main(argv=None):
    parser = argparse.ArgumentParser(prog="railway-engine component labelling")
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("prepare")
    source = build.add_mutually_exclusive_group(required=True)
    source.add_argument(
        "--assignment", help="JSON path or name under output/labelling/assignments"
    )
    source.add_argument("--audit-return", help="Hash of a persisted H intake receipt")
    build.add_argument("--assignee", help="Independent reviewer UUID for a blind audit")
    build.add_argument("--mode", choices=["assisted", "blind"], required=True)
    build.add_argument("--out", type=Path, default=Path("output/labelling/checkpoint"))
    tune = commands.add_parser("learn")
    tune.add_argument("--verdict", action="append", required=True)
    tune.add_argument("--rule", action="append", default=[])
    tune.add_argument("--prompt", type=Path)
    tune.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    keys = ["RAIL_DATABASE_URL", "RAIL_USER_ID", "RAIL_WORKSPACE_ID"]
    if any(not os.environ.get(key) for key in keys):
        print("required environment: " + ", ".join(keys), file=sys.stderr)
        return 78
    try:
        with psycopg.connect(os.environ["RAIL_DATABASE_URL"]) as db:
            api = Review(
                db,
                actor_id=os.environ["RAIL_USER_ID"],
                workspace_id=os.environ["RAIL_WORKSPACE_ID"],
            )
            if args.command == "learn":
                prompt = learn(
                    api, Prompt.load(args.prompt), args.verdict, rules=args.rule
                )
                with args.out.open("x", encoding="utf-8") as handle:
                    handle.write(canonical(prompt.document) + "\n")
                print(
                    json.dumps(
                        {"version": prompt.version, "prompt_sha256": prompt.sha256}
                    )
                )
                return 0
            if args.audit_return:
                if args.mode != "blind" or not args.assignee:
                    raise ValueError("audit needs blind mode and an assignee")
                prepared = prepare_audit(api, args.audit_return, assignee=args.assignee)
            else:
                path = Path(args.assignment)
                if not path.exists() and path.name == args.assignment:
                    path = Path("output/labelling/assignments") / (
                        args.assignment + ".json"
                    )
                assignment = read_json(path)
                if set(assignment) - {"item_ids", "assignee", "pool"}:
                    raise ValueError("unknown assignment fields")
                prepared = prepare(api, **assignment, mode=args.mode)
            # Never overwrite an issued export. A failed write rolls back issuance.
            args.out.mkdir(parents=True, exist_ok=False)
            (args.out / "bundle.json").write_text(canonical(prepared["bundle"]) + "\n")
            summary = {key: value for key, value in prepared.items() if key != "bundle"}
            (args.out / "summary.json").write_text(canonical(summary) + "\n")
            print(
                json.dumps(
                    {
                        "bundle_id": prepared["bundle"]["bundle_id"],
                        "mode": args.mode,
                        "items": len(prepared["bundle"]["items"]),
                        "output": str(args.out),
                    }
                )
            )
        return 0
    except (ValueError, KeyError, OSError, ValidationError, psycopg.Error) as exc:
        print(
            json.dumps(
                {"error": "labelling_request_rejected", "type": type(exc).__name__}
            ),
            file=sys.stderr,
        )
        return 2
