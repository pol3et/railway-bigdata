"""Atomic truth intake: one validated document, one database statement."""
from psycopg.types.json import Jsonb
from .contracts import validate

def validate_return(document):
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
        return db.execute("SELECT eval.import_truth(%s,%s,%s)",
            (Jsonb(document), actor_id, workspace_id)).fetchone()[0]
