"""Component command for image rendering under an existing attributed job run."""

import argparse
import json
import os
from pathlib import Path
from uuid import UUID

import psycopg

from railway_engine.storage import Storage

from .render import PageImages, installed_renderer_config


def configured_storage():
    connection = psycopg.connect(os.environ["RAIL_DATABASE_URL"], autocommit=True)
    try:
        return Storage(os.environ["RAIL_RAW_ROOT"], connection)
    except BaseException:
        connection.close()
        raise


def main(argv=None):
    parser = argparse.ArgumentParser(prog="railway_engine component documents.images")
    parser.add_argument(
        "--manifest",
        type=Path,
        required=True,
        help="RenderPagesRequest, handoff, or {documents:[handoff,...]} JSON",
    )
    parser.add_argument(
        "--run-id", type=UUID, required=True, help="Existing ops.run attribution"
    )
    args = parser.parse_args(argv)
    document = json.loads(args.manifest.read_text())
    documents = (
        document.get("documents", [document])
        if isinstance(document, dict)
        else document
    )
    if not isinstance(documents, list) or not documents:
        parser.error("manifest must contain at least one document")
    actor = {
        "workspace_id": os.environ["RAIL_WORKSPACE_ID"],
        "user_id": os.environ.get("RAIL_USER_ID"),
    }
    store = configured_storage()
    try:
        run = store.db.execute(
            "SELECT workspace_id FROM ops.run WHERE id=%s", (args.run_id,)
        ).fetchone()
        workspace = (
            run["workspace_id"] if isinstance(run, dict) else run[0] if run else None
        )
        if str(workspace) != actor["workspace_id"]:
            parser.error("run attribution must exist in the configured workspace")
        service = PageImages(store, actor_context=actor, run_id=args.run_id)
        for doc in documents:
            if "artifact_sha" in doc:
                result = service(doc)
            else:
                if doc.get("media_type") != "application/pdf":
                    parser.error(
                        "page images require PDF handoffs; HTML uses excerpts and publisher links"
                    )
                if doc.get("retention") in ("excerpt_only", "metadata_only"):
                    parser.error("handoff has no retained original bytes")
                result = service.render_pages(
                    doc["artifact_sha256"], installed_renderer_config()
                )
            print(json.dumps(result, sort_keys=True))
        return 0
    finally:
        store.db.close()
