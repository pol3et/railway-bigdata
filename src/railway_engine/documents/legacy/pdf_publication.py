"""Weak original-edition PDF transcription rows through the canonical writer."""
from copy import deepcopy

from railway_engine.documents.native.sources import digest
from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.parse.publication import canonical_json,stable_id

from .pdf_fallback import VERSION,replay_pdf_fallback


def pdf_inputs(body,prepared):
    from railway_engine.documents.publication.lineage import require_inputs,input_entry
    from railway_engine.storage.manifests import validate_manifest
    mapping=prepared.source_map
    require_inputs(body,[(mapping["original_sha256"],"data")])
    result=deepcopy(body)
    conversion_version=mapping["conversion"]["version"]
    for sha,version in ((mapping["converted_sha256"],conversion_version),
        (digest(canonical_json(mapping["conversion"])),"legacy-conversion-receipt/"+conversion_version.rsplit("/",1)[1]),
        (digest(canonical_json(mapping)),"legacy-pdf-source-map/1"),
        (digest(canonical_json(mapping["pdf"])),"legacy-pdf-text-map/1"),
        (digest(prepared.projection),"legacy-pdf-projection/1")):
        entry=input_entry(sha,"attachment",version)
        if entry not in result["inputs"]:result["inputs"].append(entry)
    if conversion_version=="legacy-conversion/2":
        entry=input_entry(mapping["conversion"]["native_failure"]["artifact_sha256"],"attachment","legacy-native-attempt/1")
        if entry not in result["inputs"]:result["inputs"].append(entry)
    receipt=mapping["conversion"]
    result["recipe"]["settings"]["legacy_pdf"]=dict(converter_image=receipt["image_digest"],
        converter_version=receipt["converter_version"],native_failure=receipt["native_failure"],
        reader=mapping["pdf"]["reader"],effective_strength="text_layer_unchecked",numeric_eligibility="unqualified")
    return validate_manifest("input_manifest",result)


def publication_rows(prepared,original,converted,context,result,*,doc_type,policy,existing,lookup,reader=None):
    reader=reader or PDFTextReader().read
    model,mapping=prepared.model,prepared.source_map
    validate("doc-model",model);validate("doc-model",result,"ParseResult")
    replay_pdf_fallback(original,converted,prepared,reader=reader)
    if model["parse"]["parse_run_id"]!=result["parse_run_id"]:raise ValueError("legacy_pdf_reading_binding")
    source=model["source"]
    if existing and any(existing[k]!=source[k] for k in ("retention","display","rights_case")):
        raise ValueError("legacy_pdf_policy_binding")
    document=str(existing["id"]) if existing else stable_id("document",context["edition_id"],mapping["original_sha256"])
    reading=result["parse_run_id"]
    rows=dict(documents=[],parse_runs=[],pages=[],passages=[],evidence=[],tables=[],table_cells=[],counters=dict(parse_result=result))
    if not existing:
        rows["documents"].append(dict(id=document,edition_id=context["edition_id"],artifact_sha=mapping["original_sha256"],
            doc_type=doc_type,title=None,languages=[l["lang"] for l in model["languages"]],
            **{key:source[key] for key in ("retention","display","rights_case")}))
    rows["parse_runs"].append(dict(pipeline_version=VERSION,policy=policy,
        reader_plan=dict(legacy_pdf=dict(original_sha=mapping["original_sha256"],converted_sha=mapping["converted_sha256"],
            source_map_sha=digest(canonical_json(mapping)),receipt_sha=digest(canonical_json(mapping["conversion"])),reader=mapping["pdf"]["reader"])),
        status=result["status"],page_status_summary=dict(pages=[]),counts=result["counts"],
        instruction_like_text=result["instruction_like_text"]>0,seconds=str(result["cost"]["seconds"]),parse_output_sha=result["doc_model_sha256"]))
    prefix=len(mapping["transcription"]["prefix"])
    for block in model["blocks"]:
        selector=dict(selector_type="text_span",char_start=prefix+block["char_span"]["start"],
            char_end=prefix+block["char_span"]["end"],text_sha=mapping["transcription"]["text_sha256"],quote=block["text"])
        validate("locator",selector)
        key=digest(canonical_json(selector));previous=lookup(key)
        if previous and (previous["strength"]!="text_layer_unchecked" or previous["quote_exact"]!=block["text"]
            or any(previous[k]!=source[k] for k in ("retention","display"))):raise ValueError("legacy_pdf_evidence_binding")
        eid=str(previous["id"]) if previous else stable_id("evidence",mapping["original_sha256"],key)
        if not previous:
            rows["evidence"].append(dict(id=eid,artifact_sha=mapping["original_sha256"],selector_type="text_span",
                selector=selector,selector_digest=key,quote_exact=block["text"],strength="text_layer_unchecked",
                original_locator=dict(legacy=dict(original_artifact_sha=mapping["original_sha256"],
                    converted_artifact_sha=mapping["converted_sha256"],source_map_sha=digest(canonical_json(mapping)),
                    receipt_sha=digest(canonical_json(mapping["conversion"])),pdf=mapping["pdf"]["blocks"][block["block_id"]],
                    transcription_version="legacy-pdf-transcription/1")),
                created_by_run_id=model["parse"]["job_id"],**{key:source[key] for key in ("retention","display")}))
        rows["passages"].append(dict(id=stable_id(reading,block["block_id"]),document_id=document,ordinal=block["order"],
            kind=block["kind"],text=block["text"],page_no=None,bbox=None,bbox_norm=None,heading_path=block["heading_path"],
            char_start=block["char_span"]["start"],char_end=block["char_span"]["end"],language=block["lang"],
            strength="text_layer_unchecked",ocr_conf=None,flags=block["flags"],evidence_id=eid,
            **{key:source[key] for key in ("retention","display")}))
    return rows


from dataclasses import replace
from io import BytesIO
import json
import os
from pathlib import Path

from railway_engine.documents.parse.publication import DocumentPublisher
from railway_engine.documents.native.publication import NativePublisher
from railway_engine.documents.legacy.boundary import MAX_BYTES,FORMATS
from .pdf_worker import PDFTextReader


def validate_pdf_request(value):
    validate("legacy-publication",value)


class PDFPublisher(DocumentPublisher):
    """Original-bound weak PDF transcription, using the existing T API."""
    _capture_policy=NativePublisher._capture_policy

    def __init__(self,connection,storage,prepared,original,converted,*,reader=None,**kwargs):
        super().__init__(connection,storage,**kwargs)
        self.prepared,self.original,self.converted=prepared,original,converted
        self.reader=reader or PDFTextReader().read
        self._extracted=None

    def _checked_reader(self,data):
        if digest(data)!=digest(self.converted):raise ValueError("legacy_pdf_reader_binding")
        if self._extracted is None:self._extracted=self.reader(data)
        return self._extracted

    def _validate_publication(self,value):validate_pdf_request(value)

    def publish_document(self,draft,images,normalized_tables,reading_context,*,input_manifest,family_update):
        if os.environ.get("RAIL_LEGACY_FORMATS_ENABLED")!="1":raise ValueError("legacy publication is disabled")
        if draft!=self.prepared.model or normalized_tables["tables"]!=[]:raise ValueError("legacy_pdf_draft_binding")
        replay_pdf_fallback(self.original,self.converted,self.prepared,reader=self._checked_reader)
        self._capture_policy(draft,reading_context)
        enriched=pdf_inputs(input_manifest,self.prepared)
        self._store_sidecars(reading_context)
        return super().publish_document(draft,images,normalized_tables,reading_context,input_manifest=enriched,family_update=family_update)

    def _store_sidecars(self,context):
        if self.storage.db is not self.connection:raise ValueError("legacy_pdf_storage_connection_mismatch")
        owner=self._read("SELECT f.source_id FROM core.edition e JOIN raw.fetch f ON f.id=e.first_fetch_id WHERE e.id=%s",(context["edition_id"],))
        mapping=self.prepared.source_map
        objects=[(self.converted,"application/pdf","unique_derived"),
            (canonical_json(mapping["conversion"]),"application/vnd.railway.legacy-conversion+json","unique_derived"),
            (canonical_json(mapping),"application/json","regenerable"),
            (canonical_json(mapping["pdf"]),"application/json","regenerable"),
            (self.prepared.projection,"application/xhtml+xml","regenerable")]
        if self.prepared.native_attempt is not None:
            objects.append((self.prepared.native_attempt,FORMATS[mapping["original_source"]["media_type"]][2],"unique_derived"))
        for data,media,retention in objects:
            artifact=self.storage.put(BytesIO(data),dict(source_id=str(owner["source_id"]),artifact_class="parse_output",
                durability=retention,retention_class=retention,source_artifact_sha=mapping["original_sha256"],
                run_id=self.prepared.model["parse"]["job_id"],media_type=media))
            if artifact["sha256"]!=digest(data):raise ValueError("legacy_pdf_stored_hash_binding")

    def _rows(self,model,images,context,result,selectors,draft_id):
        mapping=self.prepared.source_map
        hashes=[mapping["original_sha256"],mapping["converted_sha256"]]
        if self.prepared.native_attempt is not None:hashes.append(mapping["conversion"]["native_failure"]["artifact_sha256"])
        values=[]
        for sha in hashes:
            with self.storage.open(sha,dict(purpose="parse",actor_context=context["context"])) as stream:data=stream.read(MAX_BYTES+1)
            if len(data)>MAX_BYTES or digest(data)!=sha:raise ValueError("legacy_pdf_stored_bytes_binding")
            values.append(data)
        prepared=replace(self.prepared,model=model,native_attempt=values[2] if len(values)==3 else None)
        existing=self._read("SELECT id,retention,display,rights_case FROM doc.document WHERE edition_id=%s AND artifact_sha=%s",
            (context["edition_id"],mapping["original_sha256"]))
        return publication_rows(prepared,*values[:2],context,result,doc_type=self.doc_type,policy=self.policy,existing=existing,
            lookup=lambda key:self._read("SELECT id,retention,display,strength,quote_exact FROM raw.evidence WHERE artifact_sha=%s AND selector_digest=%s",
                (mapping["original_sha256"],key)),reader=self._checked_reader)
