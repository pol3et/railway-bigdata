"""C-conformant component manifests adapted to J's current registry encoding."""

import hashlib
import json
from pathlib import Path

from .contracts import inline_schema
from .publication import canonical_json
from railway_engine.documents.tables import quality


def processor_manifests(config=None):
    digest = hashlib.sha256(
        canonical_json({"config": config or {"pipeline": "document-structure/1"}, "numeric_policy": quality.policy_digest()})
    ).hexdigest()
    manifests = json.loads(Path(__file__).with_name("processors.json").read_text())
    for manifest in manifests:
        for field in ("payload_schema", "result_schema"):
            manifest[field] = inline_schema({"$ref": manifest[field]})
        manifest["backoff"] = {
            "base_s": manifest["backoff"]["initial_s"],
            "cap_s": manifest["backoff"]["maximum_s"],
        }
        refs = manifest["test_ref"]
        manifest["test_ref"] = {
            "duplicate": refs["duplicate_effect"],
            "killed": refs["killed_at_publication"],
        }
        manifest["idempotency_template"] = manifest["idempotency_template"].replace(
            ":document-structure-1:", ":" + digest + ":"
        )
    return manifests


def register_processors(jobs, config=None):
    for manifest in processor_manifests(config):
        jobs.register(manifest)


def parse_job(ctx, payload):
    from .service import configured_service

    with configured_service(ctx, payload) as service:
        return service.run(ctx, payload)
