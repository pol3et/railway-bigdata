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
    # v1 remains registered for historical jobs; new user fetches use only v2.
    from copy import deepcopy
    fetch_only = deepcopy(next(m for m in manifests if m['processor_key'] == 'doc.parse_on_request@1'))
    fetch_only.update(processor_key='doc.parse_on_request@2', continuations=[],
        idempotency_template='doc-fetch-v2:{artifact_sha256}:{captured_at}:{source_url}:document-structure-1:{pages}:{language_hint}:{doc_type_hint}:{retention}:{display}:{rights_case}')
    manifests.append(fetch_only)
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
