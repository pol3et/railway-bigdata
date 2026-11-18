"""Review service. Host supplies the authenticated actor and workspace; never labels."""

from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from uuid import uuid4

from jsonschema import Draft202012Validator, FormatChecker
from psycopg.types.json import Jsonb
from referencing import Registry, Resource

ROOT = Path(__file__).resolve().parents[3]


def canonical(value):
    if isinstance(value, dict):
        return (
            "{"
            + ",".join(
                json.dumps(k, ensure_ascii=False) + ":" + canonical(value[k])
                for k in sorted(value)
            )
            + "}"
        )
    if isinstance(value, list):
        return "[" + ",".join(canonical(v) for v in value) + "]"
    if isinstance(value, (float, Decimal)):
        number = Decimal(str(value))
        if not number.is_finite():
            raise ValueError("nonfinite JSON number")
        if number == 0:
            return "0"
        text = format(number, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


@lru_cache(maxsize=1)
def schemas():
    documents = [
        json.loads(p.read_text())
        for p in (ROOT / "contracts/schema").glob("*.schema.json")
    ]
    return Registry().with_resources(
        (d["$id"], Resource.from_contents(d)) for d in documents
    )


def validate(name, value, fragment=""):
    doc = json.loads((ROOT / "contracts/schema" / f"{name}.schema.json").read_text())
    schema = {"$ref": doc["$id"] + fragment}
    Draft202012Validator(
        schema, registry=schemas(), format_checker=FormatChecker()
    ).validate(value)


def blind_payload(value):
    """Blind files contain no hidden proposal or model identity fields."""
    if isinstance(value, dict):
        forbidden = {
            "prelabel",
            "proposer",
            "proposer_version",
            "proposer_version_id",
            "model_family",
            "model_id",
            "model_profile",
            "prompt_sha256",
            "raw_score",
            "probability",
        }
        if forbidden.intersection(value):
            raise ValueError("blind payload contains proposal/model identity")
        for key, child in value.items():
            if key == 'review_context':
                # Strict schema confines model identity to reading-only translation
                # provenance. It carries no proposal or label model output.
                validate('review-bundle', child, '#/$defs/ReviewContext')
            else:
                blind_payload(child)
    elif isinstance(value, list):
        for child in value:
            blind_payload(child)


class Review:
    def __init__(self, connection, *, actor_id, workspace_id):
        self.db, self.actor_id, self.workspace_id = (
            connection,
            str(actor_id),
            str(workspace_id),
        )

    def as_actor(self, actor_id):
        return Review(self.db, actor_id=actor_id, workspace_id=self.workspace_id)

    def _one(self, query, params=()):
        row = self.db.execute(query, params).fetchone()
        return (
            next(iter(row.values()))
            if isinstance(row, dict)
            else row[0]
            if row
            else None
        )

    def create_item(
        self,
        kind,
        payload,
        *,
        subject_record_id=None,
        subject_refs=None,
        origin="owner",
    ):
        validate("review-bundle", payload, "#/$defs/Payload")
        data = {
            "kind": kind,
            "payload": payload,
            "payload_sha256": digest(payload),
            "subject_record_id": subject_record_id,
            "subject_refs": subject_refs or {},
            "workspace_id": self.workspace_id,
            "origin": origin,
        }
        return str(
            self._one("SELECT review.put_item(%s,%s)", (Jsonb(data), self.actor_id))
        )

    def request_review(self, assertion_id):
        return str(
            self._one(
                "SELECT review.request_review(%s,%s,%s)",
                (assertion_id, self.actor_id, self.workspace_id),
            )
        )

    def propose_identifier(self, item_id):
        return self._one("SELECT review.propose_identifier(%s)", (item_id,))

    def bundle(self, item_ids, *, assignee, mode, pool="dev", bundle_id=None):
        role = self._one("SELECT review.assignee_role(%s)", (assignee,))
        entries = []
        for iid in item_ids:
            item = self._one("SELECT review.get_item(%s)", (iid,))
            if item is None:
                raise ValueError("unknown review item")
            entry = {
                "item_id": str(iid),
                "revision": 1,
                "item_kind": item["kind"],
                "payload": item["payload"],
                "payload_sha256": item["payload_sha256"],
                "label_space": item["label_space"],
            }
            if mode == "blind":
                blind_payload(entry["payload"])
            else:
                prelabel = self._one(
                    "SELECT features->'prelabel' FROM review.proposal WHERE item_id=%s AND input_sha256=%s AND output_valid AND features ? 'prelabel' ORDER BY created_at DESC,id DESC LIMIT 1",
                    (iid, item["payload_sha256"]),
                )
                if prelabel is None:
                    raise ValueError(
                        "independent prelabel required for assisted bundle"
                    )
                entry["prelabel"] = prelabel
            if (
                entry["payload"]["kind"] in {"cases", "pages"}
                and entry["payload"]["data"]["pool"] != pool
            ):
                raise ValueError("bundle pool differs from payload")
            entries.append(entry)
        b = {
            "schema_version": "railway-review-bundle-v1",
            "bundle_id": bundle_id or str(uuid4()),
            "assignee": str(assignee),
            "assignee_role": role,
            "mode": mode,
            "created_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            "pool": pool,
            "audit_fraction": "0.05",
            "minimum_audit_items": 1,
            "items": entries,
        }
        b["bundle_sha256"] = digest(b)
        self.verify_bundle(b)
        return self._one(
            "SELECT review.issue_bundle(%s,%s,%s)",
            (Jsonb(b), self.actor_id, self.workspace_id),
        )

    @staticmethod
    def verify_bundle(b):
        validate("review-bundle", b)
        if b["bundle_sha256"] != digest(
            {k: v for k, v in b.items() if k != "bundle_sha256"}
        ):
            raise ValueError("changed bundle hash")
        for item in b["items"]:
            if item["payload_sha256"] != digest(item["payload"]):
                raise ValueError("changed payload hash")
            if b["mode"] == "blind":
                blind_payload(item["payload"])
        return b

    def import_return(self, data):
        validate("label-return", data)
        b = self._one("SELECT review.bundle_document(%s)", (data["bundle_sha256"],))
        if b is None:
            raise ValueError("unknown issued bundle")
        self.verify_bundle(b)
        if data["labeller"] != self.actor_id or b["assignee"] != self.actor_id:
            raise ValueError("bundle assignment mismatch")
        return self._one(
            "SELECT review.intake(%s,%s,%s)",
            (Jsonb(data), self.actor_id, self.workspace_id),
        )

    def apply(self, item_id, verdict_id, *, adjudicated=False):
        return str(
            self._one(
                "SELECT review.apply_decision(%s,%s,%s,%s)",
                (item_id, verdict_id, self.actor_id, adjudicated),
            )
        )

    def reversed_links(self, result_id):
        return self._one(
            "SELECT review.reversed_links(%s,%s)", (self.workspace_id, result_id)
        )

    def register_case(self, case, *, verdict_id=None):
        case = dict(case)
        case["payload_sha256"] = digest(
            {k: v for k, v in case.items() if k != "payload_sha256"}
        )
        validate("golden-case", case)
        return self._one(
            "SELECT review.register_case(%s,%s,%s)",
            (Jsonb(case), self.actor_id, verdict_id),
        )

    def expose_case(self, case_id, version, kind, ref):
        return str(
            self._one(
                "SELECT review.expose_case(%s,%s,%s,%s)", (case_id, version, kind, ref)
            )
        )
