"""Offline proposal preparation; imports still use the existing review command."""

import argparse
import json
import os
from pathlib import Path
import sys
import psycopg
from railway_engine.review import Review, canonical
from railway_engine.review.cli import read_json
from railway_engine.db.time import CanonicalWriter
from .service import load_spec, prepare, verify


def main(argv=None):
    parser = argparse.ArgumentParser()
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--spec", required=True)
    p.add_argument("--out", required=True)
    p = sub.add_parser("verify")
    p.add_argument("--bundle", required=True)
    p.add_argument("--out", required=True)
    args = parser.parse_args(argv)
    required = ["RAIL_DATABASE_URL", "RAIL_USER_ID", "RAIL_WORKSPACE_ID"]
    if args.command == "prepare":
        required.extend(["RAIL_PROJECT_WRITER_DATABASE_URL", "RAIL_RAW_ROOT"])
    if any(not os.environ.get(k) for k in required):
        print("required environment: " + ", ".join(required), file=sys.stderr)
        return 78
    try:
        with psycopg.connect(os.environ["RAIL_DATABASE_URL"]) as db:
            review = Review(
                db,
                actor_id=os.environ["RAIL_USER_ID"],
                workspace_id=os.environ["RAIL_WORKSPACE_ID"],
            )
            if args.command == "prepare":
                with Path(args.spec).open("rb") as f:
                    spec = load_spec(f.read(1048577))
                out = Path(args.out)
                out.mkdir(parents=True, exist_ok=True)
                if any((out / n).exists() for n in ("bundle.json", "proposals.json")):
                    raise ValueError("Export already exists")
                with psycopg.connect(
                    os.environ["RAIL_PROJECT_WRITER_DATABASE_URL"]
                ) as writer_db:
                    result = prepare(review, spec, CanonicalWriter(writer_db))
                (out / "bundle.json").write_text(canonical(result["bundle"]) + "\n")
                (out / "proposals.json").write_text(
                    canonical({k: v for k, v in result.items() if k != "bundle"}) + "\n"
                )
            else:
                accepted = verify(review, read_json(args.bundle))
                with Path(args.out).open("x") as f:
                    f.write(canonical(accepted) + "\n")
        return 0
    except (ValueError, KeyError, OSError, psycopg.Error) as exc:
        print(
            json.dumps(
                {"error": "project_review_rejected", "type": type(exc).__name__}
            ),
            file=sys.stderr,
        )
        return 2
