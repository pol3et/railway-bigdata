"""Canonical N job manifest and the C→J registration encoding adapter."""

import json
from pathlib import Path

from psycopg.types.json import Jsonb

from railway_engine.documents.parse.contracts import inline_schema
from railway_engine.jobs.registry import validate_manifest


def processor_manifests():
    manifests = json.loads(Path(__file__).with_name("processors.json").read_text())
    for manifest in manifests:
        for key in ("payload_schema", "result_schema"):
            manifest[key] = inline_schema({"$ref": manifest[key]})
        manifest["backoff"] = {
            "base_s": manifest["backoff"]["initial_s"],
            "cap_s": manifest["backoff"]["maximum_s"],
        }
        manifest["test_ref"] = {
            "duplicate": manifest["test_ref"]["duplicate_effect"],
            "killed": manifest["test_ref"]["killed_at_publication"],
        }
    return manifests


def register_processors(jobs):
    for manifest in processor_manifests():
        # J's Python validator names model identity fields role_label/model_id;
        # C's frozen payload (including E's continuation) names them role/model.
        # Validate their equivalent identities, then persist C names unchanged
        # through J's real SQL registry. No second payload shape is introduced.
        validation = dict(
            manifest,
            idempotency_template=manifest["idempotency_template"]
            .replace("{role}", "{role_label}")
            .replace("{model}", "{model_id}"),
        )
        validate_manifest(validation)
        stored = manifest | {
            "event_fields": {
                key: manifest["result_schema"]["properties"][key]
                for key in manifest["event_fields"]
            },
            "test_ref": json.dumps(manifest["test_ref"], sort_keys=True),
        }
        with jobs.connection() as db, db.transaction():
            jobs._lock(db, "registry:" + manifest["processor_key"])
            db.execute("SELECT ops.register_processor(%s)", (Jsonb(stored),))


def claim_job(ctx, payload):
    from .service import configured_service

    with configured_service(ctx, payload) as service:
        return service.run(ctx, payload)
