"""Atomic truth intake: one validated document, one database statement."""
from psycopg.types.json import Jsonb
from .contracts import validate

def validate_return(document):
    if isinstance(document, list):
        if not document or len(document) > 100 or any(not isinstance(d, dict) for d in document):
            raise ValueError('return batch needs 1–100 v2 return documents')
        for part in document:
            validate_return(part)
        bundles = [d['bundle_sha256'] for d in document]
        ids = [r['item_id'] for d in document for s in d['labels']['sessions'] for r in s['labels']]
        if len(set(bundles)) != len(bundles) or len(set(ids)) != len(ids):
            raise ValueError('duplicate bundle/item in return batch')
        return document
    validate("golden-return", document)
    labels = [row for session in document["labels"]["sessions"] for row in session["labels"]]
    keys = [(r["item_id"],r["revision"]) for r in labels]
    truths = [(r["item_id"],r["revision"]) for r in document["truths"]]
    expected = [(r["item_id"],r["revision"]) for r in labels if r["label"] == "confirmed"]
    if len(set(keys)) != len(keys) or len({r[0] for r in keys}) != len(keys):
        raise ValueError("duplicate label item/revision")
    if sorted(truths) != sorted(expected) or len(set(truths)) != len(truths):
        raise ValueError("each confirmed label needs exactly one truth; unsure needs none")
    for row in document["truths"]:
        validate("golden-case-v2", row["truth"])
    for row in labels:
        if row["label"] not in ("confirmed", "unsure") or not row["human_confirmed"] or not row["blind"]:
            raise ValueError("manual blind confirmation required")
    return document

def import_truth(db, document, *, actor_id, workspace_id):
    validate_return(document)
    with db.transaction():
        if isinstance(document, list):
            reports = [import_truth(db, part, actor_id=actor_id, workspace_id=workspace_id) for part in document]
            return dict(returns=reports, truths_inserted=sum(r['truths_inserted'] for r in reports if not r.get('duplicate')))
        return db.execute("SELECT eval.import_truth(%s,%s,%s)",
            (Jsonb(document), actor_id, workspace_id)).fetchone()[0]
