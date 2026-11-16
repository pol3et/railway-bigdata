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
    imported = commands.add_parser('import-manifest')
    imported.add_argument('--input', required=True, type=Path)
    imported.add_argument('--manifest', type=Path)
    acquire = commands.add_parser('acquire-recipe')
    acquire.add_argument('--recipe', required=True, type=Path)
    acquire.add_argument('--profile', required=True, type=Path)
    acquire.add_argument('--manifest', type=Path)
    args = parser.parse_args(argv)
    with psycopg.connect(os.environ["RAIL_DATABASE_URL"], autocommit=True) as db:
        store = Storage(os.environ["RAIL_RAW_ROOT"], db)
        actor = {
            "workspace_id": os.environ["RAIL_WORKSPACE_ID"],
            "user_id": os.environ.get("RAIL_USER_ID"),
        }
        if args.command == 'collect':
            with db.transaction():
                prepare_sources(db)
                register_processor(db)
            result = collect_slice(db, store, FetchGateway(store), actor_context=actor)
        else:
            from .intake import acquire_recipe, import_manifest, prepare_recipe
            from .recipes import Recipe, media_policy, validate_package
            from .registry import Profile
            if args.command == 'import-manifest':
                package = json.loads(args.input.read_text())
                recipe, profile, _ = validate_package(package)
            else:
                profile = Profile.from_config(json.loads(args.profile.read_text()))
                recipe = Recipe.from_config(json.loads(args.recipe.read_text()), profile)
            with db.transaction():
                prepare_recipe(db, recipe)
                register_processor(db)
            if args.command == 'import-manifest':
                result = import_manifest(db, store, package, actor_context=actor)
            else:
                result = acquire_recipe(db, store, FetchGateway(store, media_policy=media_policy([recipe])),
                                        recipe, profile, actor_context=actor)
            result = dict(result, ok=True)
        path = (
            args.manifest
            or Path(os.environ.get("RAIL_OUTPUT_ROOT", "output"))
            / "checkpoint/statistics-capture.json"
        )
        path.parent.mkdir(parents=True, exist_ok=True)
        output = result['manifest'] if args.command == 'acquire-recipe' else result
        path.write_text(json.dumps(output, indent=2, sort_keys=True) + "\n")
        print(
            json.dumps(
                {
                    "ok": result["ok"],
                    "manifest": str(path),
                    "datasets": len(result.get("datasets", {})) if args.command == 'collect' else 1,
                    "captures": (len(result['captures']) if args.command == 'collect' else
                                 len(result['manifest']['captures']) if args.command == 'acquire-recipe' else len(package['captures'])),
                    "drift": result.get("drift", []),
                    "failures": result.get("failures", []),
                },
                sort_keys=True,
            )
        )
        return 0 if result["ok"] else 1
