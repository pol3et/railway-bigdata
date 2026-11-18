"""Derived-reading draft. Original capture and converted proof stay distinct.

Conversion text is always weak and
numeric values are held, because a converter may rewrite text or recalculate cells.
"""
from copy import deepcopy
from dataclasses import dataclass

from railway_engine.documents.native.preparation import prepare_native
from railway_engine.documents.native.docling_reader import convert_native
from railway_engine.documents.native.sources import digest, replay_many
from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.parse.publication import canonical_json

from .boundary import POLICY, classify

VERSION="document-legacy/1"


@dataclass(frozen=True)
class PreparedLegacy:
    model: dict
    source_map: dict
    projection: bytes


def prepare_legacy(original,handoff,conversion,run_id,*,accepted_images,reader=convert_native):
    receipt=conversion.receipt
    if (digest(original)!=handoff["artifact_sha256"] or receipt.get("original_sha256")!=digest(original)
            or receipt.get("converted_sha256")!=digest(conversion.converted)
            or receipt.get("original_media_type")!=handoff["media_type"]
            or receipt.get("image_digest") not in accepted_images
            or receipt.get("policy")!=POLICY or receipt.get("effective_strength")!="text_layer_unchecked"
            or receipt.get("numeric_eligibility")!="unqualified" or receipt.get("mode")!="native"
            or receipt.get("native_failure") is not None):
        raise ValueError("legacy_conversion_binding")
    extension,target,target_mime,_=classify(original,handoff["media_type"])
    if receipt.get("converted_media_type")!=target_mime:
        raise ValueError("legacy_conversion_binding")
    native_handoff=dict(handoff,artifact_sha256=receipt["converted_sha256"],media_type=target_mime)
    native=prepare_native(conversion.converted,native_handoff,run_id,reader=reader)
    model=deepcopy(native.model)
    model["document_key"]=handoff["artifact_sha256"]
    model["source"]={k:handoff[k] for k in model["source"]}
    model["parse"]["pipeline_version"]=VERSION
    for block in model["blocks"]:
        block["source_reader"]="converted/native-"+target
        block["reader_version"]=VERSION
        block["strength"]="text_layer_unchecked"
        # Existing doc-model flag for a derived textual representation; explicit
        # conversion details live in the source map, not a new enum/schema field.
        block["flags"]=list(dict.fromkeys([*block["flags"],"transcription"]))
    for table in model["tables"]:
        table["checks"]=[dict(code="legacy_numeric_grounding",status="not_run",
                             detail="Converted text only; original numeric grounding is unqualified.")]
        for cell in table["cells"]:
            cell.update(value_num=None,missing_reason=None,publisher_status=None,
                        unit=None,scale=None,unit_source="unknown",strength="text_layer_unchecked")
            cell["flags"]=list(dict.fromkeys([*cell["flags"],"legacy_conversion"]))
    mapping=dict(schema_version="legacy-source-map/1",original_sha256=handoff["artifact_sha256"],
        converted_sha256=receipt["converted_sha256"],original_source=deepcopy(model["source"]),
        conversion=deepcopy(receipt),native=deepcopy(native.source_map))
    mapping["transcription"]=_transcription_descriptor(model,mapping)
    validate("doc-model",model)
    prepared=PreparedLegacy(model,mapping,native.projection)
    replay_legacy(original,conversion.converted,prepared)
    return prepared


def _transcription_descriptor(model,mapping):
    # A versioned transcription view, not an original-file text-layer assertion.
    # Its metadata prefix disambiguates conversions/readers/capture contexts that
    # happen to produce identical words without making metadata publisher content.
    prefix=("legacy-transcription/1\noriginal-sha256: "+mapping["original_sha256"]
        +"\nconverted-sha256: "+mapping["converted_sha256"]
        +"\nreceipt-sha256: "+digest(canonical_json(mapping["conversion"]))
        +"\nnative-map-sha256: "+digest(canonical_json(mapping["native"]))
        +"\nsource-context-sha256: "+digest(canonical_json(mapping["original_source"]))+"\n\n")
    text=prefix+"\n".join(b["text"] for b in model["blocks"])
    return dict(version="legacy-transcription/1",prefix=prefix,text_sha256=digest(text.encode()),
                block_order=[b["block_id"] for b in model["blocks"]])


def transcription_view(prepared):
    return prepared.source_map["transcription"]["prefix"]+"\n".join(b["text"] for b in prepared.model["blocks"])


def replay_legacy(original,converted,prepared):
    model,mapping=prepared.model,prepared.source_map
    native=mapping["native"]
    if (mapping["schema_version"]!="legacy-source-map/1" or digest(original)!=mapping["original_sha256"]
            or digest(converted)!=mapping["converted_sha256"] or native["artifact_sha256"]!=digest(converted)
            or model["document_key"]!=digest(original) or model["source"]!=mapping["original_source"]
            or model["parse"]["pipeline_version"]!=VERSION or model["pages"]
            or digest(prepared.projection)!=native["projection_sha256"]):
        raise ValueError("legacy_source_binding")
    if mapping["transcription"]!=_transcription_descriptor(model,mapping):
        raise ValueError("legacy_transcription_binding")
    blocks=model["blocks"]
    if set(native["blocks"])!={b["block_id"] for b in blocks}:
        raise ValueError("legacy_block_binding")
    locations=[native["blocks"][b["block_id"]] for b in blocks]
    quotes=replay_many(converted,locations)
    for block,quote in zip(blocks,quotes):
        if (block["text"]!=quote or block["text_raw"]!=quote or block["strength"]!="text_layer_unchecked"
                or "transcription" not in block["flags"]):
            raise ValueError("legacy_block_binding")
    if any(c["value_num"] is not None or c["missing_reason"] is not None or c["strength"]!="text_layer_unchecked"
           for t in model["tables"] for c in t["cells"]):
        raise ValueError("legacy_numeric_binding")
    return quotes


def legacy_input_manifest(body,prepared):
    """The original remains data; every derived byte source is an explicit input."""
    from railway_engine.documents.publication.lineage import input_entry,require_inputs
    from railway_engine.storage.manifests import validate_manifest
    mapping=prepared.source_map
    require_inputs(body,[(mapping["original_sha256"],"data")])
    result=deepcopy(body)
    conversion=mapping["conversion"]
    for sha,version in [
        (mapping["converted_sha256"],"legacy-conversion/1"),
        (digest(canonical_json(conversion)),"legacy-conversion-receipt/1"),
        (digest(canonical_json(mapping)),"legacy-source-map/1"),
        (digest(canonical_json(mapping["native"])),"native-source/1"),
        (digest(prepared.projection),"native-projection/1"),
    ]:
        entry=input_entry(sha,"attachment",version)
        if entry not in result["inputs"]:
            result["inputs"].append(entry)
    result["recipe"]["settings"]["legacy"]=dict(converter_image=conversion["image_digest"],
        converter_version=conversion["converter_version"],policy_version=conversion["policy"]["version"],
        effective_strength="text_layer_unchecked",numeric_eligibility="unqualified")
    return validate_manifest("input_manifest",result)


def legacy_rows(prepared,original,converted,context,result,*,doc_type,policy,existing_document,lookup_evidence):
    """Stage T rows using verified converted selectors and weak original passages.

    The original edition is reused. There is no invented fetch of derived bytes.
    Evidence describes the exact retained converted artifact; conversion lineage
    belongs to this reading, rather than being asserted as original byte proof.
    """
    from railway_engine.documents.native.preparation import PreparedNative,PIPELINE
    from railway_engine.documents.native.publication import publication_rows
    from railway_engine.documents.parse.publication import stable_id
    from railway_engine.documents.parse.safety import instruction_like

    replay_legacy(original,converted,prepared)
    mapping=prepared.source_map
    native=mapping["native"]
    model=deepcopy(prepared.model)
    model["document_key"]=mapping["converted_sha256"]
    model["source"]["artifact_sha256"]=mapping["converted_sha256"]
    model["source"]["media_type"]=mapping["conversion"]["converted_media_type"]
    model["parse"]["pipeline_version"]=PIPELINE
    for block in model["blocks"]:
        block["strength"]="native_verified"  # Exact text of converted bytes only.
        block["flags"]=["instruction_like"] if instruction_like(block["text"]) else []
    for table in model["tables"]:
        for cell in table["cells"]:
            cell["strength"]="native_verified"
            cell["flags"]=[]
    native_prepared=PreparedNative(model,native,prepared.projection,native["backend"],0.0)
    rows=publication_rows(native_prepared,converted,context,result,
        source_map_sha=digest(canonical_json(native)),doc_type=doc_type,policy=policy,
        existing_document=existing_document,lookup_evidence=lambda key:None)
    document=str(existing_document["id"]) if existing_document else stable_id("document",context["edition_id"],mapping["original_sha256"])
    for row in rows["documents"]:
        row["id"]=document
        row["artifact_sha"]=mapping["original_sha256"]
    flags={b["order"]:b["flags"] for b in prepared.model["blocks"]}
    rows["evidence"]=[]
    stream=mapping["transcription"]
    for row,block in zip(rows["passages"],prepared.model["blocks"]):
        row["document_id"]=document
        row["strength"]="text_layer_unchecked"
        row["flags"]=deepcopy(flags[row["ordinal"]])
        selector=dict(selector_type="text_span",char_start=len(stream["prefix"])+block["char_span"]["start"],
            char_end=len(stream["prefix"])+block["char_span"]["end"],text_sha=stream["text_sha256"],quote=block["text"])
        key=digest(canonical_json(selector))
        previous=lookup_evidence(key)
        if previous and (previous["strength"]!="text_layer_unchecked" or previous["quote_exact"]!=block["text"]
            or any(previous[k]!=prepared.model["source"][k] for k in ("retention","display"))):
            raise ValueError("legacy_evidence_binding")
        eid=str(previous["id"]) if previous else stable_id("evidence",mapping["original_sha256"],key)
        if not previous:
            rows["evidence"].append(dict(id=eid,artifact_sha=mapping["original_sha256"],selector_type="text_span",
                selector=selector,selector_digest=key,quote_exact=block["text"],strength="text_layer_unchecked",
                retention=prepared.model["source"]["retention"],display=prepared.model["source"]["display"],
                created_by_run_id=prepared.model["parse"]["job_id"],original_locator=dict(legacy=dict(
                    original_artifact_sha=mapping["original_sha256"],converted_artifact_sha=mapping["converted_sha256"],
                    source_map_sha=digest(canonical_json(mapping)),receipt_sha=digest(canonical_json(mapping["conversion"])),
                    native=native["blocks"][block["block_id"]],transcription_version="legacy-transcription/1"))))
        row["evidence_id"]=eid
    for row in rows["tables"]:
        row["document_id"]=document
    for row in rows["parse_runs"]:
        row["pipeline_version"]=VERSION
        row["reader_plan"]=dict(legacy=dict(original_sha=mapping["original_sha256"],
            converted_sha=mapping["converted_sha256"],source_map_sha=digest(canonical_json(mapping)),
            receipt_sha=digest(canonical_json(mapping["conversion"])),
            converter_version=mapping["conversion"]["converter_version"]))
    return rows
