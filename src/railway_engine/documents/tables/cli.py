"""Queue enrichment of stored readings; do not mutate or fetch source documents."""

import argparse
import json
import os
from dataclasses import fields
from pathlib import Path
from uuid import UUID

from jsonschema import Draft202012Validator

from railway_engine.jobs.runner import JobContext, Jobs

from .jobs import config_digest, processor_manifests
from .service import validate_config


def main(argv=None):
    parser = argparse.ArgumentParser(prog="railway-engine component documents.tables")
    parser.add_argument(
        "--manifest",
        type=Path,
        required=True,
        help="JSON documents with artifact_sha, reading_id, pages, context",
    )
    parser.add_argument("--wait", type=int, default=0)
    args = parser.parse_args(argv)
    if not 0 <= args.wait <= 1200:
        parser.error("--wait must be between 0 and 1200 seconds")
    config = validate_config(
        json.loads(Path(os.environ["RAIL_TABLES_CONFIG"]).read_text())
    )
    manifest = json.loads(args.manifest.read_text())
    prepared = []
    schema = processor_manifests(config)[0]["payload_schema"]
    for item in manifest["documents"]:
        payload = {
            "artifact_sha": item.get("artifact_sha", item.get("artifact_sha256")),
            "reading_id": item["reading_id"],
            "pages": sorted(item["pages"]),
            "reader": "tables/1",
            "config_digest": config_digest(config),
        }
        Draft202012Validator(schema).validate(payload)
        context = JobContext(
            **{
                f.name: UUID(item["context"][f.name])
                if item["context"].get(f.name)
                else None
                for f in fields(JobContext)
            }
        )
        prepared.append((payload, context, item.get("priority_class", "scheduled")))
    jobs = Jobs(os.environ["RAIL_JOB_DATABASE_URL"])
    results = []
    for payload, context, priority in prepared:
        queued = jobs.submit("doc.tables_ocr@1", payload, priority, context=context)
        result = {"reading_id": payload["reading_id"], "queued": queued}
        if args.wait:
            result["outcome"] = jobs.wait(queued["run_id"], args.wait, context=context)
        results.append(result)
    print(json.dumps({"documents": results}, default=str))
    return int(
        any(
            x.get("outcome", {}).get("status") in {"failed", "cancelled"}
            for x in results
        )
    )
