"""Queue stored-document handoffs through J; workers write measured manifests."""

import argparse
import json
import os
from dataclasses import fields
from pathlib import Path
from uuid import UUID

from railway_engine.jobs.runner import JobContext, Jobs

from .contracts import validate


def main(argv=None):
    parser = argparse.ArgumentParser(prog="railway-engine component documents.parse")
    parser.add_argument(
        "--manifest",
        type=Path,
        required=True,
        help="JSON documents list; each item is a frozen DocumentHandoff",
    )
    parser.add_argument(
        "--wait",
        type=int,
        default=0,
        help="wait at most this many seconds per queued document",
    )
    args = parser.parse_args(argv)
    if args.wait < 0:
        parser.error("--wait must be non-negative")
    manifest = json.loads(args.manifest.read_text())
    payloads = manifest["documents"]
    for payload in payloads:
        validate("handoff", payload)
    jobs = Jobs(os.environ["RAIL_JOB_DATABASE_URL"])
    results = []
    for payload in payloads:
        context = JobContext(
            **{
                f.name: UUID(payload["context"][f.name])
                if payload["context"][f.name]
                else None
                for f in fields(JobContext)
            }
        )
        key = (
            "doc.parse_on_request@1"
            if payload["trigger"] == "on_request"
            else "doc.parse@1"
        )
        queued = jobs.submit(key, payload, payload["priority_class"], context=context)
        item = {
            "artifact_sha": payload["artifact_sha256"],
            "queued": {k: str(v) if v is not None else None for k, v in queued.items()},
        }
        if args.wait:
            item["outcome"] = jobs.wait(queued["run_id"], args.wait, context=context)
        results.append(item)
    print(json.dumps({"documents": results}, default=str, ensure_ascii=False))
    return int(
        any(
            x.get("outcome", {}).get("status") in {"failed", "cancelled"}
            for x in results
        )
    )
