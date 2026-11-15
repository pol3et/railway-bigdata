"""Immutable prompt snapshots. Only persisted, current development verdicts tune."""

import copy
import json
from dataclasses import dataclass

from psycopg.types.json import Jsonb

from railway_engine.review import ROOT, canonical, digest


@dataclass(frozen=True)
class Prompt:
    _encoded: str

    @classmethod
    def load(cls, path=None):
        path = path or ROOT / "config/review/prelabel-dev-examples.json"
        from pathlib import Path

        return cls.from_document(json.loads(Path(path).read_text()))

    @classmethod
    def from_document(cls, document):
        if set(document) != {
            "schema_version",
            "version",
            "parent_sha256",
            "rules",
            "examples",
        }:
            raise ValueError("invalid prompt snapshot")
        if (
            document["schema_version"] != 1
            or type(document["version"]) is not int
            or document["version"] < 1
        ):
            raise ValueError("invalid prompt version")
        if (
            not isinstance(document["rules"], list)
            or len(document["rules"]) > 100
            or any(
                not isinstance(rule, str) or not 1 <= len(rule) <= 2000
                for rule in document["rules"]
            )
            or not isinstance(document["examples"], list)
            or len(document["examples"]) > 100
        ):
            raise ValueError("invalid prompt content")
        return cls(canonical(document))

    @property
    def document(self):
        return json.loads(self._encoded)

    @property
    def version(self):
        return self.document["version"]

    @property
    def sha256(self):
        # Fixed instructions belong to the identity too.
        return digest({"config": config(), "snapshot": self.document})


def config():
    return json.loads((ROOT / "config/review/prelabel.yaml").read_text())


def scoped_item(api, item_id):
    item = api._one("SELECT review.get_item(%s)", (item_id,))
    if item is None or item["workspace_id"] != api.workspace_id:
        raise ValueError("unknown item or workspace mismatch")
    if digest(item["payload"]) != item["payload_sha256"]:
        raise ValueError("item input hash mismatch")
    return item


def correction(api, verdict_id):
    value = api._one(
        "SELECT to_jsonb(v) FROM review.verdict v WHERE id=%s", (verdict_id,)
    )
    if value is None:
        raise ValueError("persisted development verdict required")
    item = scoped_item(api, value["item_id"])
    data = item["payload"]["data"]
    # Explicit dev attribution is required for non-case/page kinds too.
    if (
        data.get("pool", item["subject_refs"].get("pool")) != "dev"
        or item["subject_refs"].get("pool", "dev") != "dev"
    ):
        raise ValueError("only development corrections may tune")
    latest = api._one(
        "SELECT verdict_id FROM review.decision WHERE item_id=%s ORDER BY decided_at DESC,id DESC LIMIT 1",
        (item["id"],),
    )
    if (
        str(latest) != str(verdict_id)
        or value["sub_labels"].get("human_confirmed") is not True
        or value["sub_labels"].get("return_row", {}).get("confirmation")
        != "needs_change"
    ):
        raise ValueError("current confirmed development correction required")
    if value["label"] in {"unsure", "cannot_tell"}:
        raise ValueError("uncertain development correction")
    conflict = api._one(
        """SELECT EXISTS(SELECT 1 FROM review.verdict v WHERE v.item_id=%s AND v.label<>%s
        AND v.created_at>(SELECT max(decided_at) FROM review.decision WHERE item_id=%s))""",
        (item["id"], value["label"], item["id"]),
    )
    if conflict:
        raise ValueError("conflicting development correction")
    if item["payload"]["kind"] == "cases":
        case = api._one(
            "SELECT payload FROM eval.dev_cases WHERE case_id=%s AND case_version=%s",
            (data["case_id"], data["case_version"]),
        )
        if case is None or case != data:
            raise ValueError("registered unexposed development case required")
    if item["payload"]["kind"] == "pages":
        heldout = api._one(
            """SELECT EXISTS(SELECT 1 FROM review.item WHERE payload->>'kind'='pages'
            AND payload#>>'{data,artifact_sha256}'=%s AND payload#>>'{data,page_no}'=%s
            AND (payload#>>'{data,pool}'<>'dev' OR coalesce(subject_refs->>'pool','dev')<>'dev'))""",
            (data["artifact_sha256"], str(data["page_no"])),
        )
        if heldout:
            raise ValueError("held-out page is not development material")
    return {
        "item_id": item["id"],
        "input_sha256": item["payload_sha256"],
        "verdict_id": str(verdict_id),
        "revision": value["revision"],
        "payload": copy.deepcopy(item["payload"]),
        "label": value["label"],
        "confirmation": "needs_change",
        "note": value["note"],
    }


def validate_examples(api, prompt):
    for example in prompt.document["examples"]:
        if correction(api, example["verdict_id"]) != example:
            raise ValueError("changed development example provenance")
    # Rules are accepted only in an owner-created, hash-bound snapshot.
    if prompt.document["examples"] or prompt.document["rules"]:
        stored = api._one(
            "SELECT result FROM ops.admin_action WHERE action='label.prompt_created' AND target_id=%s AND workspace_id=%s",
            (prompt.sha256, api.workspace_id),
        )
        if stored != prompt.document:
            raise ValueError("unregistered development prompt")


def learn(api, prompt, verdict_ids, *, rules=()):
    """Append a reviewed snapshot; no runtime prompt or current version is changed."""
    if not verdict_ids:
        raise ValueError("development corrections required")
    with api.db.transaction():
        validate_examples(api, prompt)
        examples = [correction(api, vid) for vid in sorted(set(verdict_ids))]
        document = prompt.document
        by_item = {e["item_id"]: e for e in document["examples"]}
        by_item.update({e["item_id"]: e for e in examples})
        document.update(
            version=prompt.version + 1,
            parent_sha256=prompt.sha256,
            examples=sorted(by_item.values(), key=lambda e: e["item_id"]),
            rules=list(dict.fromkeys([*document["rules"], *rules])),
        )
        new = Prompt.from_document(document)
        api.db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,7))", (new.sha256,)
        )
        if api._one(
            "SELECT EXISTS(SELECT 1 FROM ops.admin_action WHERE action='label.prompt_created' AND target_id=%s AND workspace_id=%s)",
            (new.sha256, api.workspace_id),
        ):
            return new
        for example in examples:
            if example["payload"]["kind"] == "cases":
                data = example["payload"]["data"]
                api.expose_case(
                    data["case_id"],
                    data["case_version"],
                    "proposer_version",
                    new.sha256,
                )
        api.db.execute(
            """INSERT INTO ops.admin_action(workspace_id,actor_user_id,action,target_kind,target_id,request_id,params,result)
            VALUES(%s,%s,'label.prompt_created','prompt',%s,uuidv7(),%s,%s)""",
            (
                api.workspace_id,
                api.actor_id,
                new.sha256,
                Jsonb({"parent_sha256": prompt.sha256}),
                Jsonb(document),
            ),
        )
        return new
