"""Operator intake of a retained conversion for an already captured original."""
from dataclasses import fields
from io import BytesIO
import os
from uuid import UUID

from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.parse.publication import canonical_json
from railway_engine.jobs import JobContext

from .boundary import MAX_BYTES, sha,FORMATS
from .jobs import configuration_digest
from .packet import validate_conversion


def queue_retained(jobs,storage,handoff,original,conversion,config,*,connection):
    """Caller owns the transaction and supplies Jobs.connection's dictionary rows.

    This registers only derived artifacts and a new job, never a source, capture,
    rights decision or edition. Failure rolls back all registrations/submission.
    The original must already exist under an authoritative captured handoff.
    """
    if os.environ.get("RAIL_LEGACY_FORMATS_ENABLED")!="1":
        raise ValueError("legacy_routing_disabled")
    if storage.db is not connection:raise ValueError("legacy_intake_connection_mismatch")
    validate("handoff",handoff)
    validate_conversion(original,conversion)
    if (sha(original)!=handoff["artifact_sha256"] or handoff["media_type"]!=conversion.receipt["original_media_type"]
        or conversion.receipt["image_digest"] not in config["approved_images"]
        or conversion.receipt["mode"] not in {"native","pdf_fallback"}):
        raise ValueError("legacy_intake_conversion_binding")
    owner=storage._row(handoff["artifact_sha256"])
    if not owner or owner["byte_count"]!=len(original):raise ValueError("legacy_intake_original_binding")
    with storage.open(handoff["artifact_sha256"],dict(purpose="parse",actor_context=handoff["context"])) as stream:
        if stream.read(MAX_BYTES+1)!=original:raise ValueError("legacy_intake_original_binding")
    captured=connection.execute("SELECT e.id,f.requested_uri,r.retention,r.display,r.rights_case "
        "FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id "
        "JOIN acq.rights_check r ON r.id=f.rights_check_id "
        "WHERE f.artifact_sha=%s AND e.captured_at=%s AND f.requested_uri=%s",
        (handoff["artifact_sha256"],handoff["captured_at"],handoff["source_url"])).fetchall()
    if (len(captured)!=1 or any(captured[0][key]!=handoff[key] for key in ("retention","display","rights_case"))):
        raise ValueError("legacy_intake_capture_policy_binding")
    receipt=canonical_json(conversion.receipt)
    objects=[(conversion.converted,conversion.receipt["converted_media_type"]),
             (receipt,"application/vnd.railway.legacy-conversion+json")]
    if conversion.receipt["version"]=="legacy-conversion/2":
        objects.append((conversion.native_attempt,FORMATS[handoff["media_type"]][2]))
    for data,media in objects:
        artifact=storage.put(BytesIO(data),dict(source_id=str(owner["source_id"]),artifact_class="parse_output",
            durability="unique_derived",retention_class="unique_derived",source_artifact_sha=handoff["artifact_sha256"],
            run_id=None,media_type=media))
        if artifact["sha256"]!=sha(data):raise ValueError("legacy_intake_stored_hash_binding")
    payload=dict(handoff=handoff,converted_sha256=sha(conversion.converted),receipt_sha256=sha(receipt),
                 config_digest=configuration_digest(config))
    context=JobContext(**{f.name:UUID(handoff["context"][f.name]) if handoff["context"][f.name] else None for f in fields(JobContext)})
    key="doc.legacy_parse_on_request@1" if handoff["trigger"]=="on_request" else "doc.legacy_parse@1"
    return jobs.submit(key,payload,handoff["priority_class"],context=context,connection=connection)
