"""H processors. Effects and completion share J's fenced publication transaction.

The intake worker receives R's Storage port as context.storage; it never opens an
unverified file path. Component composition supplies that port before invocation.
"""

import hashlib
import json
from contextlib import closing
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

from . import ROOT, Review


def processor_manifests():
    """Resolve C's frozen schema URIs for J, which takes inline schema objects."""
    manifests = json.loads(Path(__file__).with_name("processors.json").read_text())
    for manifest in manifests:
        for key in ("payload_schema", "result_schema"):
            uri = manifest[key]
            name = uri.removeprefix("https://railway.invalid/contracts/jobs/")
            if name == uri or "/" in name or not name.endswith(".schema.json"):
                raise ValueError("nonlocal processor contract")
            manifest[key] = json.loads((ROOT / "contracts/jobs" / name).read_text())
    return manifests


def result(ids, *, counters=None, failures=None):
    return {
        "artifact_sha": None,
        "byte_count": 0,
        "record_count": len(ids),
        "upstream_version": None,
        "reading_id": None,
        "output_ids": ids,
        "counters": counters or {},
        "failures": failures or [],
    }


def publish(ctx, operation):
    if ctx.request.user_id is None:
        raise ValueError("review jobs require an authenticated actor")
    with ctx.jobs.connection() as db:
        prior = db.execute(
            "SELECT status,result FROM ops.run WHERE id=%s AND workspace_id=%s",
            (ctx.claim.run["id"], ctx.request.workspace_id),
        ).fetchone()
        if prior and prior["status"] == "succeeded":
            return prior["result"]
    with ctx.jobs.publication(ctx.claim) as db:
        api = Review(
            db, actor_id=ctx.request.user_id, workspace_id=ctx.request.workspace_id
        )
        outcome = operation(api)
        ctx.jobs.complete(ctx.claim, outcome, connection=db)
    return outcome


def bundle_job(ctx, payload):
    def operation(api):
        first = api._one("SELECT review.get_item(%s)", (payload["item_ids"][0],))
        if first is None:
            raise ValueError("unknown review item")
        pool = first["payload"]["data"].get("pool", "dev")
        b = api.bundle(
            **payload,
            pool=pool,
            bundle_id=str(
                uuid5(NAMESPACE_URL, "review.bundle:" + str(ctx.claim.run["id"]))
            ),
        )
        return result([b["bundle_id"]], counters={"items": len(b["items"])})

    return publish(ctx, operation)


def intake_job(ctx, payload):
    # R controls access and hash verification. Recheck the exact transported bytes
    # before parsing, to keep the job payload bound to its immutable input.
    storage = getattr(ctx, "storage", None)
    if storage is None:
        raise ValueError("review intake requires the Storage.open port")
    with closing(
        storage.open(
            payload["return_artifact_sha"],
            {
                "purpose": "review.intake",
                "evidence_id": None,
                "actor_context": {
                    "workspace_id": str(ctx.request.workspace_id),
                    "user_id": str(ctx.request.user_id) if ctx.request.user_id else None,
                },
            },
        )
    ) as stream:
        data = stream.read(20 * 1024 * 1024 + 1)
    if (
        len(data) > 20 * 1024 * 1024
        or hashlib.sha256(data).hexdigest() != payload["return_artifact_sha"]
    ):
        raise ValueError("return artifact hash/size mismatch")
    labels = json.loads(data)
    if labels.get("bundle_sha256") != payload["bundle_sha256"]:
        raise ValueError("return artifact names another bundle")

    def operation(api):
        report = api.import_return(labels)
        failures = [
            {
                "code": "review_row_rejected",
                "subject": r["item_id"],
                "detail": r["reason"],
            }
            for r in report["rejected_rows"]
        ]
        failures += [
            {"code": "review_conflict", "subject": r["item_id"], "detail": r["reason"]}
            for r in report["conflicts"]
        ]
        return result(
            [],
            counters={
                k: report[k] for k in ("accepted", "rejected", "conflicting", "noop")
            },
            failures=failures,
        )

    return publish(ctx, operation)


def apply_job(ctx, payload):
    def operation(api):
        item = api._one("SELECT review.get_item(%s)", (payload["item_id"],))
        verdict = api._one(
            "SELECT revision FROM review.verdict WHERE id=%s AND item_id=%s",
            (payload["verdict_id"], payload["item_id"]),
        )
        if (
            item is None
            or item["payload_sha256"] != payload["payload_sha256"]
            or verdict != payload["revision"]
        ):
            raise ValueError("apply item/hash/revision mismatch")
        return result([api.apply(payload["item_id"], payload["verdict_id"])])

    return publish(ctx, operation)


def identifier_job(ctx, payload):
    def operation(api):
        ids = api._one(
            "SELECT review.identifier_items(%s,%s,%s)",
            (payload["subject_id"], payload["object_id"], payload["payload_sha256"]),
        )
        if not ids:
            raise ValueError("identifier item does not exist")
        results = []
        for iid in ids:
            proposal = api.propose_identifier(iid)
            expected = {key: payload[key] for key in ("scheme", "namespace", "value")}
            if (
                proposal["label"] == "yes"
                and expected not in proposal["features"]["compatible_identifiers"]
            ):
                raise ValueError(
                    "identifier payload does not match acquired identifiers"
                )
            results.append(proposal["id"])
        return result(results)

    return publish(ctx, operation)
