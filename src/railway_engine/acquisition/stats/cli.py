"""Component command for P's fixed loader; no central command edits."""

import argparse
import json
import os
from pathlib import Path

import psycopg

from railway_engine.acquisition.gateway import FetchGateway
from railway_engine.storage import Storage

from .collect import collect_slice
from .service import prepare_sources, register_processor


def main(argv=None):
    parser = argparse.ArgumentParser(prog="railway-engine component acquisition.stats")
    commands = parser.add_subparsers(dest="command", required=True)
    collect = commands.add_parser("collect")
    collect.add_argument("--slice", choices=["checkpoint-statistics"], required=True)
    collect.add_argument("--manifest", type=Path)
    args = parser.parse_args(argv)
    with psycopg.connect(os.environ["RAIL_DATABASE_URL"], autocommit=True) as db:
        store = Storage(os.environ["RAIL_RAW_ROOT"], db)
        with db.transaction():
            prepare_sources(db)
            register_processor(db)
        actor = {
            "workspace_id": os.environ["RAIL_WORKSPACE_ID"],
            "user_id": os.environ.get("RAIL_USER_ID"),
        }
        result = collect_slice(db, store, FetchGateway(store), actor_context=actor)
        path = (
            args.manifest
            or Path(os.environ.get("RAIL_OUTPUT_ROOT", "output"))
            / "checkpoint/statistics-capture.json"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
        print(
            json.dumps(
                {
                    "ok": result["ok"],
                    "manifest": str(path),
                    "datasets": len(result["datasets"]),
                    "captures": len(result["captures"]),
                    "drift": result["drift"],
                    "failures": result["failures"],
                },
                sort_keys=True,
            )
        )
        return 0 if result["ok"] else 1
