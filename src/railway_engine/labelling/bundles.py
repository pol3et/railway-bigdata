"""Issue assisted bundles and fresh blind items through H's hash-bound intake."""

import copy
from math import ceil

from railway_engine.review import blind_payload, digest

from .prompts import scoped_item
from .service import normal


def audit_sample(item_ids):
    ids = sorted(set(item_ids), key=digest)
    return ids[: max(1, ceil(len(ids) / 20))] if ids else []


def _blind(api, item):
    payload = copy.deepcopy(item["payload"])
    data = payload["data"]
    if payload["kind"] in {"cases", "pages"}:
        data.update(
            pool="dev", human_confirmed=False, confirmed_by=None, confirmed_at=None
        )
        if payload["kind"] == "cases":
            # Retain only the question and task category. No reference answer,
            # expected passage list, explanatory reason, action or coverage leaks.
            data["expected_answer"].update(
                claims=[],
                verdicts=[],
                coverage=[],
                widget_refs=[],
                limitations=[],
                next_actions=[],
                question=None,
                reason=None,
            )
            data.update(required_passages=[], frozen_version=None)
            data["payload_sha256"] = digest(
                {k: v for k, v in data.items() if k != "payload_sha256"}
            )
        else:
            data.update(regions=[], cells=[], reading_order=[])
    blind_payload(payload)
    # A different issued item is necessary: changing the original payload would
    # break H's immutable input hash and make returned blind work unimportable.
    return api.create_item(
        item["kind"],
        payload,
        subject_record_id=item["subject_record_id"],
        subject_refs={
            "audit_of": item["id"],
            "source_pool": item["subject_refs"].get(
                "pool", item["payload"]["data"].get("pool")
            ),
            "pool": "audit",
            "input_sha256": item["payload_sha256"],
        },
        origin="audit",
    )


def prepare(api, item_ids, *, assignee, mode, pool=None):
    if (
        mode not in {"blind", "assisted"}
        or not item_ids
        or len(set(item_ids)) != len(item_ids)
    ):
        raise ValueError("unique nonempty item list and explicit mode required")
    with api.db.transaction():
        items = [scoped_item(api, iid) for iid in item_ids]
        escalations = []
        if mode == "blind":
            ids = [_blind(api, item) for item in items]
            resolved_pool = "dev"
        else:
            ids = list(item_ids)
            pools = {item["payload"]["data"].get("pool", "dev") for item in items}
            if len(pools) != 1:
                raise ValueError("mixed pools require separate assignments")
            resolved_pool = pools.pop()
            for item in items:
                proposal = api._one(
                    "SELECT features FROM review.proposal WHERE item_id=%s AND input_sha256=%s AND output_valid AND features ? 'prelabel' ORDER BY created_at DESC,id DESC LIMIT 1",
                    (item["id"], item["payload_sha256"]),
                )
                if proposal is None:
                    raise ValueError(
                        "independent prelabel unavailable; prepare blind/manual labels"
                    )
                refs, prelabel = item["subject_refs"], proposal["prelabel"]
                for ours, other in [
                    (prelabel.get("model_family"), refs.get("evaluated_model_family")),
                    (proposal.get("model_id"), refs.get("evaluated_model_id")),
                    (proposal.get("system_id"), refs.get("evaluated_system_id")),
                ]:
                    if (
                        not normal(ours)
                        or not normal(other)
                        or normal(ours) == normal(other)
                    ):
                        raise ValueError("known independent proposal required")
                if prelabel["abstained"] or prelabel["complex"]:
                    escalations.append(item["id"])
        if pool is not None and pool != resolved_pool:
            raise ValueError("assignment pool mismatch")
        bundle = api.bundle(ids, assignee=assignee, mode=mode, pool=resolved_pool)
        return {
            "bundle": bundle,
            "escalations": escalations,
            "audit": {"fraction": "0.05", "minimum": 1, "completed": False},
            "prelabel_available": mode == "assisted",
        }


def prepare_audit(api, return_sha256, *, assignee):
    receipt = api._one(
        "SELECT result FROM ops.admin_action WHERE action='review.intake' AND target_id=%s AND workspace_id=%s",
        (return_sha256, api.workspace_id),
    )
    if receipt is None or not receipt["audit_required_item_ids"]:
        raise ValueError("persisted accepted prelabels required for audit")
    ids = receipt["audit_required_item_ids"]
    for iid in ids:
        reviewer = api._one(
            "SELECT reviewer_user_id FROM review.verdict WHERE item_id=%s AND sub_labels->>'return_sha256'=%s",
            (iid, return_sha256),
        )
        if str(reviewer) == str(assignee):
            raise ValueError("audit requires an independent person")
    return prepare(api, ids, assignee=assignee, mode="blind")


def audit_status(api, return_sha256):
    receipt = api._one(
        "SELECT result FROM ops.admin_action WHERE action='review.intake' AND target_id=%s AND workspace_id=%s",
        (return_sha256, api.workspace_id),
    )
    if receipt is None:
        raise ValueError("unknown intake receipt")
    status = {"pending": [], "agreed": [], "conflicts": []}
    for iid in receipt["audit_required_item_ids"]:
        item = scoped_item(api, iid)
        original = api._one(
            "SELECT to_jsonb(v) FROM review.verdict v WHERE item_id=%s AND sub_labels->>'return_sha256'=%s",
            (iid, return_sha256),
        )
        audit = api._one(
            """SELECT to_jsonb(v) FROM review.item i JOIN review.verdict v ON v.item_id=i.id
            WHERE i.workspace_id=%s AND i.origin='audit' AND i.subject_refs->>'audit_of'=%s
            AND i.subject_refs->>'input_sha256'=%s AND v.blind AND v.reviewer_user_id<>%s
            AND v.sub_labels->>'human_confirmed'='true' ORDER BY v.created_at DESC,v.id DESC LIMIT 1""",
            (
                api.workspace_id,
                iid,
                item["payload_sha256"],
                original["reviewer_user_id"],
            ),
        )
        key = (
            "pending"
            if audit is None
            else "agreed"
            if audit["label"] == original["label"]
            and audit["label"] not in {"unsure", "cannot_tell"}
            else "conflicts"
        )
        status[key].append(iid)
    return dict(
        status,
        completed=not status["pending"],
        requires_adjudication=bool(status["conflicts"]),
    )
