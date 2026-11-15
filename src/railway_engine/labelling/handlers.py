"""Dedicated batch queue, gateway reuse and J's atomic publication fence."""

import json
from pathlib import Path

from railway_engine.jobs.runner import LeaseLost
from railway_engine.review import ROOT, Review
from railway_engine.review.handlers import result


def processor_manifests():
    manifests = json.loads(Path(__file__).with_name("processors.json").read_text())
    for manifest in manifests:
        # C's serialized manifest stays canonical; J takes these runtime names.
        manifest["backoff"] = {
            "base_s": manifest["backoff"]["initial_s"],
            "cap_s": manifest["backoff"]["maximum_s"],
        }
        manifest["test_ref"] = {
            "duplicate": manifest["test_ref"]["duplicate_effect"],
            "killed": manifest["test_ref"]["killed_at_publication"],
        }
        for key in ("payload_schema", "result_schema"):
            name = manifest[key].split("/")[-1]
            manifest[key] = json.loads((ROOT / "contracts/jobs" / name).read_text())
    return manifests


class _IdentityPayload(dict):
    """J formats host identity names; only C's five payload keys go on the wire."""

    def __init__(self, payload, model_id):
        super().__init__(payload)
        self.identity = {
            "role_label": "label.prelabel",
            "prompt_version": payload["prompt_sha256"],
            "model_id": model_id,
            "input_digest": payload["input_sha256"],
        }

    def __missing__(self, key):
        return self.identity[key]


def submit(jobs, proposer, item_id, *, context):
    if (
        str(context.workspace_id) != proposer.review.workspace_id
        or context.user_id is None
    ):
        raise ValueError("prelabel host context mismatch")
    payload = _IdentityPayload(
        proposer.job_payload(item_id), proposer.gateway.profile.model_id
    )
    return jobs.submit(
        "label.prelabel@1", payload, priority_class="learning", context=context
    )


def prelabel_job(ctx, payload):
    proposer = getattr(ctx, "prelabeller", None)
    if proposer is None:
        raise ValueError("host must attach a qualified independent Prelabeller")
    if (
        str(ctx.request.workspace_id) != proposer.review.workspace_id
        or ctx.request.user_id is None
    ):
        raise ValueError("prelabel job scope mismatch")
    with ctx.jobs.connection() as db:
        prior = db.execute(
            "SELECT status,result FROM ops.run WHERE id=%s AND workspace_id=%s",
            (ctx.claim.run["id"], ctx.request.workspace_id),
        ).fetchone()
        if prior and prior["status"] == "succeeded":
            return prior["result"]
    if not ctx.jobs.heartbeat(ctx.claim):
        raise LeaseLost("prelabel job no longer owns its lease")
    proposal = proposer.propose(
        payload,
        {"kind": "job", "run_id": str(ctx.claim.run["id"]), "step": "label.prelabel"},
        images=getattr(ctx, "images", None),
    )
    with ctx.jobs.publication(ctx.claim) as db:
        api = Review(
            db, actor_id=ctx.request.user_id, workspace_id=ctx.request.workspace_id
        )
        proposal_id = proposer.persist(api, proposal)
        outcome = result(
            [proposal_id],
            counters={
                "proposed": 1,
                "escalated": int(proposal["prelabel"]["abstained"]),
            },
        )
        ctx.jobs.complete(ctx.claim, outcome, connection=db)
    return outcome
