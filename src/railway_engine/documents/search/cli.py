"""Component CLI: index a manifest, or explicitly install deployment indexes."""

import argparse
import json
import os
from dataclasses import fields
from pathlib import Path
from uuid import UUID

import psycopg
from jsonschema import validate

from railway_engine.documents.parse.service import publication_role
from railway_engine.jobs.runner import JobContext, Jobs

from .jobs import processor_manifests


def main(argv=None):
    parser = argparse.ArgumentParser(prog="railway-engine component documents.search")
    commands = parser.add_subparsers(dest="command", required=True)
    index = commands.add_parser("index", help="enqueue frozen doc.embed payloads")
    index.add_argument("--manifest", type=Path, required=True)
    index.add_argument("--wait", type=int, default=0)
    commands.add_parser(
        "install-indexes", help="deployment only; migrator connection required"
    )
    args = parser.parse_args(argv)
    if args.command == "install-indexes":
        from .indexes import install_indexes

        with (
            psycopg.connect(os.environ["RAIL_MIGRATOR_DATABASE_URL"]) as connection,
            publication_role(connection, "data_owner"),
        ):
            install_indexes(connection)
        print(json.dumps({"indexes": "installed"}))
        return 0
    if args.wait < 0:
        parser.error("--wait must be non-negative")
    manifest = json.loads(args.manifest.read_text())
    context = JobContext(
        **{
            f.name: UUID(manifest["context"][f.name])
            if manifest["context"].get(f.name)
            else None
            for f in fields(JobContext)
        }
    )
    schema = processor_manifests()[0]["payload_schema"]
    payloads = manifest["documents"]
    for payload in payloads:
        validate(payload, schema)
    jobs = Jobs(os.environ["RAIL_JOB_DATABASE_URL"])
    results = []
    for payload in payloads:
        queued = jobs.submit("doc.embed@1", payload, "scheduled", context=context)
        item = {
            ("reading_id" if "reading_id" in payload else "document_id"): payload.get(
                "reading_id", payload.get("document_id")
            ),
            "queued": queued,
        }
        if args.wait:
            item["outcome"] = jobs.wait(queued["run_id"], args.wait, context=context)
        results.append(item)
    print(json.dumps({"documents": results}, default=str))
    return int(
        any(
            x.get("outcome", {}).get("status") in {"failed", "cancelled"}
            for x in results
        )
    )
