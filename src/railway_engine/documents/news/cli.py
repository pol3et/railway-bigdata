"""Queue claims from captured, published documents; never start a live collector."""

import argparse
import json
import os
from dataclasses import fields
from pathlib import Path
from uuid import UUID

import psycopg
from psycopg.rows import dict_row

from railway_engine.documents.parse.contracts import validate
from railway_engine.jobs.runner import JobContext, Jobs
from railway_engine.storage import Storage

from .service import claim_payload


def main(argv=None):
    parser = argparse.ArgumentParser(prog="railway-engine component documents.news")
    sub = parser.add_subparsers(dest="command", required=True)
    claims = sub.add_parser(
        "claims", help="queue bounded extraction from published primary text"
    )
    claims.add_argument("--manifest", type=Path, required=True)
    claims.add_argument("--model", required=True)
    claims.add_argument("--prompt-version", required=True)
    claims.add_argument("--wait", type=int, default=0)
    args = parser.parse_args(argv)
    if not 0 <= args.wait <= 60:
        parser.error("--wait must be between 0 and 60 seconds")
    try:
        manifest = json.loads(args.manifest.read_text())
        payloads = manifest["documents"]
        if not isinstance(payloads, list):
            raise TypeError()
        for handoff in payloads:
            validate("handoff", handoff)
    except (OSError, ValueError, KeyError, TypeError):
        print(
            json.dumps(
                {"ok": False, "code": "document_manifest_unavailable_or_invalid"}
            )
        )
        return 2
    missing = []
    queued = []
    jobs = Jobs(os.environ["RAIL_JOB_DATABASE_URL"])
    with (
        psycopg.connect(
            os.environ["RAIL_ADMIN_RO_DATABASE_URL"],
            autocommit=True,
            row_factory=dict_row,
        ) as reader,
        psycopg.connect(os.environ["RAIL_DATABASE_URL"], autocommit=True) as store_db,
    ):
        storage = Storage(os.environ["RAIL_RAW_ROOT"], store_db)
        for handoff in payloads:
            source = reader.execute(
                """SELECT r.id FROM doc.document d JOIN core.readings_at() r ON r.edition_id=d.edition_id
                JOIN doc.parse_run pr ON pr.reading_id=r.id WHERE d.artifact_sha=%s AND r.processor_key IN ('doc.parse@1','doc.parse_on_request@1')
                ORDER BY r.published_at DESC LIMIT 1""",
                (handoff["artifact_sha256"],),
            ).fetchone()
            if not source:
                missing.append(
                    {
                        "artifact_sha": handoff["artifact_sha256"],
                        "reason": "published_text_unavailable",
                    }
                )
                continue
            passages = reader.execute(
                "SELECT id FROM doc.passage WHERE reading_id=%s AND strength<>'generated' AND text<>'' ORDER BY ordinal",
                (source["id"],),
            ).fetchall()
            context = JobContext(
                **{
                    f.name: UUID(handoff["context"][f.name])
                    if handoff["context"][f.name]
                    else None
                    for f in fields(JobContext)
                }
            )
            for start in range(0, len(passages), 10):
                payload = claim_payload(
                    reader,
                    storage,
                    source["id"],
                    [p["id"] for p in passages[start : start + 10]],
                    model=args.model,
                    prompt_version=args.prompt_version,
                    actor_context=handoff["context"],
                )
                item = jobs.submit(
                    "doc.claim_extract@1",
                    payload,
                    handoff["priority_class"],
                    context=context,
                )
                if args.wait:
                    item["outcome"] = jobs.wait(
                        item["run_id"], args.wait, context=context
                    )
                queued.append(item)
    print(
        json.dumps(
            {
                "queued": len(queued),
                "runs": queued,
                "missing": missing,
                "human_sample_status": "pending; workers emit sample reports, human confirmation is separate",
            },
            default=str,
        )
    )
    return (
        2
        if missing
        else int(
            any(
                item.get("outcome", {}).get("status") in ("failed", "cancelled")
                for item in queued
            )
        )
    )
