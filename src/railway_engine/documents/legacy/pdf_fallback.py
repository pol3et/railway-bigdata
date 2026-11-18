"""Weak derived-PDF transcriptions with a bounded model-free reader.

PDF pages belong to the converted representation, never the original OLE source.
Direct extraction is private to the resource-limited child (and owned unit controls).
"""
from copy import deepcopy
from dataclasses import dataclass
from html import escape
from importlib.metadata import version
from io import BytesIO

from railway_engine.documents.legacy.packet import validate_conversion
from railway_engine.documents.native.preparation import prepare_native
from railway_engine.documents.native.sources import digest
from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.parse.publication import canonical_json

VERSION="document-legacy-pdf/1"


@dataclass(frozen=True)
class PreparedPDF:
    model:dict
    source_map:dict
    projection:bytes
    native_attempt:bytes|None=None


def _extract_pdf_text(data):
    from pypdf import PdfReader
    if not 0<len(data)<=32*1024*1024:raise ValueError("legacy_pdf_input_limit")
    reader=PdfReader(BytesIO(data),strict=True)
    if reader.is_encrypted or not 0<len(reader.pages)<=256:raise ValueError("legacy_pdf_unavailable")
    pages=[]
    total=0
    for page in reader.pages:
        text=page.extract_text() or ""
        total+=len(text)
        if total>1_000_000:raise ValueError("legacy_pdf_text_limit")
        pages.append(text)
    return dict(reader="pypdf/"+version("pypdf"),pages=pages)


def descriptor(model,mapping):
    prefix=("legacy-pdf-transcription/1\noriginal-sha256: "+mapping["original_sha256"]
        +"\nconverted-sha256: "+mapping["converted_sha256"]
        +"\nreceipt-sha256: "+digest(canonical_json(mapping["conversion"]))
        +"\npdf-map-sha256: "+digest(canonical_json(mapping["pdf"]))
        +"\nsource-context-sha256: "+digest(canonical_json(mapping["original_source"]))+"\n\n")
    text=prefix+"\n".join(b["text"] for b in model["blocks"])
    return dict(version="legacy-pdf-transcription/1",prefix=prefix,text_sha256=digest(text.encode()),
                block_order=[b["block_id"] for b in model["blocks"]])


def transcription_view(prepared):
    return prepared.source_map["transcription"]["prefix"]+"\n".join(b["text"] for b in prepared.model["blocks"])


def prepare_pdf_fallback(original,handoff,conversion,run_id,*,accepted_images,reader=None):
    if reader is None:
        from .pdf_worker import PDFTextReader
        reader=PDFTextReader().read
    receipt=conversion.receipt
    try:
        if receipt.get("version")=="legacy-conversion/2":
            from .reader_conversion import validate_reader_fallback
            validate_reader_fallback(original,conversion)
        else:validate_conversion(original,conversion)
    except ValueError:raise ValueError("legacy_pdf_conversion_binding") from None
    if (digest(original)!=handoff["artifact_sha256"] or receipt["original_media_type"]!=handoff["media_type"]
        or receipt["image_digest"] not in accepted_images or receipt["mode"]!="pdf_fallback"
        or (receipt["version"]=="legacy-conversion/1" and receipt["native_failure"]!="native_conversion_failed")):
        raise ValueError("legacy_pdf_conversion_binding")
    extracted=reader(conversion.converted)
    nonempty=[(i+1,text) for i,text in enumerate(extracted["pages"]) if text.strip()]
    html=("<!doctype html><html><body>"+"".join('<p>'+escape(text)+'</p>' for number,text in nonempty)+"</body></html>").encode()
    projected_handoff=dict(handoff,artifact_sha256=digest(html),media_type="text/html")
    # Use C's existing model assembler only. This is generated inert text, not
    # an assertion that Docling read an original native-format publisher file.
    assembled=prepare_native(html,projected_handoff,run_id,reader=lambda data,mime:dict(
        pipeline="SimplePipeline",backend="derived-pdf-text-projection",reader_version=extracted["reader"],model_calls=0))
    model=deepcopy(assembled.model)
    model["document_key"]=handoff["artifact_sha256"]
    model["source"]={key:handoff[key] for key in model["source"]}
    model["parse"]["pipeline_version"]=VERSION
    paths={canonical_json(entry["original"]):entry["projection_path"] for entry in assembled.source_map["entries"]}
    anchors={}
    for block in model["blocks"]:
        location=assembled.source_map["blocks"][block["block_id"]]
        number,text=nonempty[location["ordinal"]]
        span=location["span"]
        anchors[block["block_id"]]=dict(converted_page=number,span=deepcopy(span),quote=deepcopy(location["quote"]),
                                       page_text_sha256=digest(text.encode()),projection_path=paths[canonical_json(location)])
        block.update(strength="text_layer_unchecked",source_reader="converted-pdf-transcription",reader_version=extracted["reader"])
        block["flags"]=list(dict.fromkeys([*block["flags"],"transcription"]))
        block["regions"]=[dict(kind="html",xpath=paths[canonical_json(location)],css=None,
            quote=dict(prefix="",exact=block["text"],suffix=""),position=dict(start=0,end=len(block["text"])))]
    if model["tables"] or model["pages"]:raise ValueError("legacy_pdf_projection_binding")
    mapping=dict(schema_version="legacy-pdf-source-map/1",original_sha256=digest(original),
        converted_sha256=digest(conversion.converted),original_source=deepcopy(model["source"]),conversion=deepcopy(receipt),
        projection_sha256=digest(assembled.projection),
        pdf=dict(reader=extracted["reader"],page_count=len(extracted["pages"]),blocks=anchors))
    mapping["transcription"]=descriptor(model,mapping)
    validate("doc-model",model)
    result=PreparedPDF(model,mapping,assembled.projection,getattr(conversion,"native_attempt",None))
    replay_pdf_fallback(original,conversion.converted,result,reader=lambda data:extracted)
    return result


def replay_pdf_fallback(original,converted,prepared,*,reader=None):
    if reader is None:
        from .pdf_worker import PDFTextReader
        reader=PDFTextReader().read
    model,mapping=prepared.model,prepared.source_map
    if mapping["conversion"].get("version")=="legacy-conversion/2":
        from .reader_conversion import ReaderFallbackConversion,validate_reader_fallback
        validate_reader_fallback(original,ReaderFallbackConversion(converted,mapping["conversion"],prepared.native_attempt))
    if (digest(original)!=mapping["original_sha256"] or digest(converted)!=mapping["converted_sha256"]
        or model["document_key"]!=digest(original) or model["source"]!=mapping["original_source"]
        or model["parse"]["pipeline_version"]!=VERSION or model["pages"] or model["tables"]
        or mapping["projection_sha256"]!=digest(prepared.projection)
        or mapping["transcription"]!=descriptor(model,mapping)
        or set(mapping["pdf"]["blocks"])!={b["block_id"] for b in model["blocks"]}):
        raise ValueError("legacy_pdf_source_binding")
    extracted=reader(converted)
    if extracted["reader"]!=mapping["pdf"]["reader"] or len(extracted["pages"])!=mapping["pdf"]["page_count"]:
        raise ValueError("legacy_pdf_reader_binding")
    quotes=[]
    offset=0
    for ordinal,block in enumerate(model["blocks"]):
        anchor=mapping["pdf"]["blocks"][block["block_id"]]
        if type(anchor["converted_page"]) is not int or not 1<=anchor["converted_page"]<=len(extracted["pages"]):
            raise ValueError("legacy_pdf_quote_binding")
        text=extracted["pages"][anchor["converted_page"]-1]
        lo,hi=anchor["span"]["start"],anchor["span"]["end"]
        expected_region=dict(kind="html",xpath=anchor["projection_path"],css=None,
            quote=dict(prefix="",exact=block["text"],suffix=""),position=dict(start=0,end=len(block["text"])))
        if (type(lo) is not int or type(hi) is not int or not 0<=lo<hi<=len(text)
            or digest(text.encode())!=anchor["page_text_sha256"] or text[lo:hi]!=block["text"]
            or block["text"]!=block["text_raw"] or anchor["quote"]["exact"]!=block["text"]
            or anchor["quote"]["prefix"]!=text[max(0,lo-32):lo] or anchor["quote"]["suffix"]!=text[hi:hi+32]
            or block["strength"]!="text_layer_unchecked" or "transcription" not in block["flags"]
            or block["order"]!=ordinal or block["char_span"]!=dict(start=offset,end=offset+len(block["text"]))
            or block["regions"]!=[expected_region]):
            raise ValueError("legacy_pdf_quote_binding")
        offset+=len(block["text"])+1
        quotes.append(block["text"])
    return quotes
