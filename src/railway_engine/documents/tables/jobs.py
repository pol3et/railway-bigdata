"""C's immutable job shape, adapted to J's registry encoding."""

import hashlib
import json
from pathlib import Path

from railway_engine.documents.parse.contracts import inline_schema
from railway_engine.documents.parse.publication import canonical_json
from . import quality


def config_digest(config):
    return hashlib.sha256(
        canonical_json({"pipeline": "tables/1", "config": config, "numeric_policy": quality.policy_digest()})
    ).hexdigest()


def processor_manifests(config):
    from .service import validate_config

    validate_config(config)
    manifests = json.loads(Path(__file__).with_name("processors.json").read_text())
    for manifest in manifests:
        for key in ("payload_schema", "result_schema"):
            manifest[key] = inline_schema({"$ref": manifest[key]})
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
            ":tables-1:", ":" + config_digest(config) + ":"
        )
    return manifests


def register_processors(jobs, config):
    for manifest in processor_manifests(config):
        jobs.register(manifest)


def tables_job(ctx, payload):
    from .service import configured_service

    with configured_service(ctx) as service:
        return service.run(ctx, payload)
