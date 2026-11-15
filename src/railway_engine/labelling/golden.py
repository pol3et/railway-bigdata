"""One-file manual truth returns; no model prediction is used as a label."""
from copy import deepcopy
from datetime import UTC, datetime

def make_return(bundle, truths, *, unsure=None, annotations=None):
    issued = bundle["review_bundle"]
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    rows, values = [], []
    annotations = annotations or {}
    for item_id in sorted(set(truths) | set(unsure or {})):
        extra = annotations.get(item_id, {})
        pending = item_id in (unsure or {})
        revision = extra.get("revision", 1)
        rows.append(dict(item_id=item_id, revision=revision, label="unsure" if pending else "confirmed",
            unsure_reason=(unsure or {}).get(item_id), related_kind=None, note=extra.get("note"),
            evidence_opened=extra.get("evidence_opened", []), time_spent_ms=extra.get("time_spent_ms", 0),
            blind=True, confirmation="unsure" if pending else "needs_change", human_confirmed=True))
        if not pending:
            truth = deepcopy(truths[item_id])
            truth.update(human_confirmed=True, confirmed_by=issued["assignee"], confirmed_at=now)
            values.append(dict(item_id=item_id, revision=revision, truth=truth))
    return dict(schema_version="railway-golden-return-v2", bundle_sha256=bundle["bundle_sha256"],
        labels=dict(schema_version="railway-label-return-v1", bundle_sha256=issued["bundle_sha256"],
            labeller=issued["assignee"], exported_utc=now, sessions=[dict(kind="cases",
                input_sha256=issued["bundle_sha256"], labels=rows)], conflicts=[]), truths=values)
