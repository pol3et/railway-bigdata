"""Original-edition weak transcription publisher, behind a default-off gate."""
from dataclasses import replace
from io import BytesIO
import os
from railway_engine.documents.parse.publication import DocumentPublisher,canonical_json
from railway_engine.documents.native.publication import NativePublisher
from railway_engine.documents.native.sources import digest

from .boundary import MAX_BYTES
from .preparation import legacy_input_manifest,legacy_rows,replay_legacy


def validate_request(value):
    from railway_engine.documents.parse.contracts import validate
    try:
        validate("legacy-publication", value)
    except ValueError:
        raise ValueError("legacy publication contract violation") from None


class LegacyPublisher(DocumentPublisher):
    # Share the verified immutable-capture policy guard, not the native port.
    _capture_policy=NativePublisher._capture_policy

    def __init__(self,connection,storage,prepared,original,converted,**kwargs):
        super().__init__(connection,storage,**kwargs)
        self.prepared,self.original,self.converted=prepared,original,converted

    def _validate_publication(self,request):
        validate_request(request)

    def publish_document(self,draft,images,normalized_tables,reading_context,*,input_manifest,family_update):
        if os.environ.get("RAIL_LEGACY_FORMATS_ENABLED")!="1":
            raise ValueError("legacy publication is disabled")
        if draft!=self.prepared.model or normalized_tables["tables"]!=draft["tables"]:
            raise ValueError("legacy_draft_binding")
        replay_legacy(self.original,self.converted,self.prepared)
        self._capture_policy(draft,reading_context)
        enriched=legacy_input_manifest(input_manifest,self.prepared)
        self._store_sidecars(reading_context)
        return super().publish_document(draft,images,normalized_tables,reading_context,
                                        input_manifest=enriched,family_update=family_update)

    def _store_sidecars(self,context):
        if self.storage.db is not self.connection:
            raise ValueError("legacy_storage_connection_mismatch")
        owner=self._read("SELECT f.source_id FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id WHERE e.id=%s",
                         (context["edition_id"],))
        mapping=self.prepared.source_map
        objects=[(self.converted,mapping["conversion"]["converted_media_type"],"unique_derived"),
                 (canonical_json(mapping["conversion"]),"application/vnd.railway.legacy-conversion+json","unique_derived"),
                 (canonical_json(mapping),"application/json","regenerable"),
                 (canonical_json(mapping["native"]),"application/json","regenerable"),
                 (self.prepared.projection,"application/xhtml+xml","regenerable")]
        for data,media,retention in objects:
            artifact=self.storage.put(BytesIO(data),dict(source_id=str(owner["source_id"]),
                artifact_class="parse_output",durability=retention,retention_class=retention,
                source_artifact_sha=mapping["original_sha256"],run_id=self.prepared.model["parse"]["job_id"],media_type=media))
            if artifact["sha256"]!=digest(data):
                raise ValueError("legacy_stored_hash_mismatch")

    def _rows(self,model,images,context,result,selectors,draft_id):
        mapping=self.prepared.source_map
        data=[]
        for sha in (mapping["original_sha256"],mapping["converted_sha256"]):
            with self.storage.open(sha,dict(purpose="parse",actor_context=context["context"])) as stream:
                raw=stream.read(MAX_BYTES+1)
            if len(raw)>MAX_BYTES or digest(raw)!=sha:
                raise ValueError("legacy_stored_bytes_binding")
            data.append(raw)
        existing=self._read("SELECT id,retention,display,rights_case FROM doc.document WHERE edition_id=%s AND artifact_sha=%s",
            (context["edition_id"],mapping["original_sha256"]))
        return legacy_rows(replace(self.prepared,model=model),*data,context,result,doc_type=self.doc_type,
            policy=self.policy,existing_document=existing,lookup_evidence=lambda key:self._read(
                "SELECT id,retention,display,strength,quote_exact FROM raw.evidence WHERE artifact_sha=%s AND selector_digest=%s",
                (mapping["original_sha256"],key)))
