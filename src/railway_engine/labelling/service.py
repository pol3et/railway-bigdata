"""Pre-labels are immutable proposals, never verdicts or golden answers."""

import base64
import hashlib
import json
from datetime import UTC, datetime

from jsonschema import ValidationError
from psycopg.types.json import Jsonb

from railway_engine.review import canonical, digest, validate

from .prompts import config, scoped_item, validate_examples


def normal(value):
    return value.strip().casefold() if isinstance(value, str) else ""


class Prelabeller:
    def __init__(self, review, gateway, prompt):
        self.review, self.gateway, self.prompt = review, gateway, prompt
        self.system_id = config()["system_id"]

    @property
    def proposer_version(self):
        p = self.gateway.profile
        # Model/family/revision changes are a new proposer, even with the same prompt.
        identity = digest(
            {
                "provider": p.provider,
                "model": p.model_id,
                "revision": p.revision,
                "family": normal(p.family),
                "system": self.system_id,
                "prompt": self.prompt.sha256,
            }
        )[:32]
        return f"label.prelabel.{identity}@{self.prompt.version}"

    def item(self, item_id):
        item = scoped_item(self.review, item_id)
        refs, p = item["subject_refs"], self.gateway.profile
        required = [
            refs.get("evaluated_model_family"),
            refs.get("evaluated_model_id"),
            refs.get("evaluated_system_id"),
            p.family,
            p.model_id,
            self.system_id,
        ]
        if not all(normal(x) for x in required) or (
            normal(p.family) == normal(refs["evaluated_model_family"])
            or normal(p.model_id) == normal(refs["evaluated_model_id"])
            or normal(self.system_id) == normal(refs["evaluated_system_id"])
            or normal(self.gateway.evaluated_family)
            != normal(refs["evaluated_model_family"])
        ):
            raise ValueError("known independent model, family and system required")
        if str(self.gateway.workspace_id) != self.review.workspace_id:
            raise ValueError("gateway workspace mismatch")
        return item

    def job_payload(self, item_id):
        item = self.item(item_id)
        return {
            "item_id": item["id"],
            "input_sha256": item["payload_sha256"],
            "proposer_version": self.proposer_version,
            "prompt_sha256": self.prompt.sha256,
            "model_family": self.gateway.profile.family,
        }

    def room_left(self, role):
        room = self.gateway.room_left(role)
        # G uses null for the explicitly unbilled course profile. J expects an
        # integer even for a zero-estimate job; paid admission still happens in G.
        if room["money_left"] is None:
            room = dict(room, money_left=0)
            if self.gateway.profile.name != "course":
                room["state"] = "off"
        return room

    def propose(self, payload, run_ref, *, images=None):
        item = self.item(payload["item_id"])
        if payload != self.job_payload(item["id"]):
            raise ValueError("stale input, proposer or prompt")
        validate_examples(self.review, self.prompt)
        # Page pixels must be supplied by the host through registered R storage.
        if item["payload"]["kind"] == "pages" and not images:
            raise ValueError("page pre-label requires qualified image evidence")
        if item["payload"]["kind"] == "pages":
            try:
                if len(images) != 1 or not images[0].startswith(
                    (
                        "data:image/png;base64,",
                        "data:image/jpeg;base64,",
                        "data:image/webp;base64,",
                    )
                ):
                    raise ValueError("expected a single embedded raster")
                raster = base64.b64decode(images[0].split(",", 1)[1], validate=True)
                if (
                    hashlib.sha256(raster).hexdigest()
                    != item["payload"]["data"]["image_sha_view"]
                ):
                    raise ValueError("wrong raster")
            except (ValueError, TypeError) as exc:
                raise ValueError("page image hash mismatch") from exc
        for attempt in range(2):
            try:
                return self._attempt(
                    item, payload, run_ref, images=images, retry=bool(attempt)
                )
            except (ValueError, ValidationError):
                if attempt == 0:
                    continue
        # Read the gateway ledger, never manufacture a successful model call.
        call = self.review._one(
            """SELECT to_jsonb(c) FROM ops.model_call c WHERE run_id=%s
            AND role_label='label.prelabel' AND workspace_id=%s ORDER BY created_at DESC,id DESC LIMIT 1""",
            (run_ref["run_id"], self.review.workspace_id),
        )
        if call is None:
            raise ValueError("invalid proposal has no recorded gateway attempt")
        prelabel = {
            **payload,
            "proposed_labels": [],
            "abstained": True,
            "complex": True,
            "reason": "Invalid model output; manual review required",
            "created_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        return {
            "prelabel": prelabel,
            "model_call_id": str(call["id"]),
            "run_id": str(run_ref["run_id"]),
            "profile": call["model_profile"],
            "model_id": call["model_id"],
            "system_id": self.system_id,
            "output_valid": False,
        }

    def _attempt(self, item, payload, run_ref, *, images, retry):
        allowed = ["label"]
        if item["payload"]["kind"] == "cases":
            allowed += ["intent", "answer_type"]
        if item["payload"]["kind"] == "answers":
            allowed += [
                "claim:" + claim["id"] for claim in item["payload"]["data"]["claims"]
            ]
        schema = {
            "type": "object",
            "additionalProperties": False,
            "required": ["proposed_labels", "abstained", "complex", "reason"],
            "properties": {
                "proposed_labels": {
                    "type": "array",
                    "maxItems": 100,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["field", "label"],
                        "properties": {
                            "field": {"type": "string", "enum": allowed},
                            "label": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 120,
                            },
                        },
                    },
                },
                "abstained": {"type": "boolean"},
                "complex": {"type": "boolean"},
                "reason": {"type": ["string", "null"], "maxLength": 2000},
            },
        }
        messages = [
            {
                "role": "system",
                "content": config()["instructions"]
                + "\n"
                + canonical(self.prompt.document),
            },
            {
                "role": "user",
                "content": canonical(
                    {
                        "item_id": item["id"],
                        "payload": item["payload"],
                        "label_space": item["label_space"],
                    }
                ),
            },
        ]
        result = self.gateway.complete(
            "label.prelabel",
            messages,
            None,
            schema,
            images,
            run_ref,
            "batch",
            prompt_version=self.prompt.sha256,
            reuse=not retry,
        )
        output = result["output"]
        output = json.loads(output) if isinstance(output, str) else output
        labels = output["proposed_labels"]
        if len({label["field"] for label in labels}) != len(labels):
            raise ValueError("duplicate proposed field")
        for label in labels:
            if label["field"] == "label" or label["field"].startswith("claim:"):
                if label["label"] not in item["label_space"]:
                    raise ValueError("proposed label outside label space")
            else:
                data = dict(item["payload"]["data"], **{label["field"]: label["label"]})
                validate("golden-case", data)
        # Complex items must take LA's edit path, never its one-click accept path.
        if output["complex"]:
            output = dict(output, abstained=True)
        if output["abstained"]:
            output = dict(
                output,
                proposed_labels=[],
                reason=output["reason"] or "Human review required",
            )
        elif sum(x["field"] == "label" for x in labels) != 1:
            raise ValueError("one overall proposed label required")
        prelabel = {
            **payload,
            **output,
            "created_at": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        }
        validate("prelabel", prelabel)
        return {
            "prelabel": prelabel,
            "model_call_id": result["attempt_id"],
            "run_id": str(run_ref["run_id"]),
            "profile": result["profile"],
            "model_id": result["model_id"],
            "system_id": self.system_id,
            "output_valid": True,
        }

    def persist(self, api, proposal):
        """Called only inside the runner's fenced owner publication transaction."""
        prelabel = proposal["prelabel"]
        validate("prelabel", prelabel)
        current = self.job_payload(prelabel["item_id"])
        if any(prelabel[key] != value for key, value in current.items()):
            raise ValueError("stale proposal")
        item = scoped_item(api, prelabel["item_id"])
        call = api._one(
            "SELECT to_jsonb(c) FROM ops.model_call c WHERE id=%s",
            (proposal["model_call_id"],),
        )
        statuses = {"ok"} if proposal["output_valid"] else {"ok", "rejected"}
        if (
            not call
            or call["status"] not in statuses
            or call["role_label"] != "label.prelabel"
            or str(call["workspace_id"]) != api.workspace_id
            or call["model_id"] != proposal["model_id"]
        ):
            raise ValueError("proposal requires successful independent gateway attempt")
        api.db.execute(
            "SELECT pg_advisory_xact_lock(hashtextextended(%s,8))",
            (prelabel["item_id"] + prelabel["proposer_version"],),
        )
        key, version = prelabel["proposer_version"].rsplit("@", 1)
        api.db.execute(
            """INSERT INTO review.proposer_version(proposer_key,version,method,code_ref,model_profile,prompt_sha256,status)
            VALUES(%s,%s,'llm','railway_engine.labelling.handlers:prelabel_job',%s,%s,'shadow') ON CONFLICT DO NOTHING""",
            (key, int(version), proposal["profile"], prelabel["prompt_sha256"]),
        )
        pv = api._one(
            "SELECT id FROM review.proposer_version WHERE proposer_key=%s AND version=%s AND prompt_sha256=%s AND model_profile=%s",
            (key, int(version), prelabel["prompt_sha256"], proposal["profile"]),
        )
        if not pv:
            raise ValueError("proposer version conflict")
        prior = api._one(
            "SELECT id FROM review.proposal WHERE item_id=%s AND proposer_version_id=%s AND input_sha256=%s",
            (item["id"], pv, item["payload_sha256"]),
        )
        if prior:
            return str(prior)
        label = (
            "abstain"
            if prelabel["abstained"]
            else next(
                x["label"] for x in prelabel["proposed_labels"] if x["field"] == "label"
            )
        )
        return str(
            api._one(
                """INSERT INTO review.proposal(item_id,proposer_version_id,label,features,reason_code,output_valid,input_sha256,model_call_id,run_id)
            VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                (
                    item["id"],
                    pv,
                    label,
                    Jsonb(proposal),
                    "human_review_required"
                    if prelabel["abstained"]
                    else "independent_prelabel",
                    proposal["output_valid"],
                    item["payload_sha256"],
                    proposal["model_call_id"],
                    proposal["run_id"],
                ),
            )
        )
