"""Unpaginated native draft plus original-bound sidecars; no publication I/O."""

from dataclasses import dataclass
from datetime import UTC, datetime
from time import perf_counter
import unicodedata
from uuid import uuid4

from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.parse.safety import instruction_like

from .admission import NativeInputError
from .docling_reader import convert_native
from .sources import VERSION, anchor, cell_anchor, digest, extract_source, projection

PIPELINE = "document-native/1"


@dataclass(frozen=True)
class PreparedNative:
    model: dict
    source_map: dict
    projection: bytes
    backend: dict
    seconds: float


def _region(location, projection_path):
    selector = location["selector"]
    if selector["selector_type"] == "office_paragraph":
        return dict(kind="office", part=selector["part"],
                    paragraph_index=selector["paragraph_index"], run_span=location["span"])
    if selector["selector_type"] == "sheet_cell":
        return dict(kind="sheet", workbook_member=selector["workbook_member"],
                    sheet=selector["sheet"], range=selector["cell"])
    if location["media_type"] in {"text/html", "application/xhtml+xml"}:
        return dict(kind="html", xpath=location["path"], css=None,
                    quote=location["quote"], position=location["span"])
    # Markdown and CSV are represented by the retained inert projection. Their
    # authoritative selectors remain text_span/csv_cell in the source-map sidecar.
    exact = location["quote"]["exact"]
    return dict(kind="html", xpath=projection_path, css=None,
                quote=dict(prefix="", exact=exact, suffix=""),
                position=dict(start=0, end=len(exact)))


def prepare_native(data, handoff, run_id, *, reader=convert_native):
    started = perf_counter()
    now = datetime.now(UTC).isoformat().replace("+00:00", "Z")
    # Cheap refusal before invoking third-party readers. Validate the complete
    # closed handoff as well; do not treat hints as trusted metadata.
    if digest(data) != handoff["artifact_sha256"]:
        raise NativeInputError("native_artifact_mismatch")
    if handoff["pages"] is not None:
        raise NativeInputError("native_has_no_pages")
    if handoff["retention"] != "original_bytes":
        raise NativeInputError("native_requires_retained_bytes")
    validate("handoff", handoff)
    source = extract_source(data, handoff["media_type"])
    backend = reader(data, handoff["media_type"])
    if backend["pipeline"] != "SimplePipeline" or backend["model_calls"] != 0:
        raise NativeInputError("native_backend_policy_mismatch")
    projected = projection(source)
    source_map = dict(projected["source_map"], blocks={}, cells={})
    source_map["backend"] = {key:backend[key] for key in
                             ["pipeline", "backend", "reader_version", "model_calls"]}
    blocks, tables, offset, headings = [], [], 0, []
    table_anchors = {}
    for i, fragment in enumerate(source["fragments"]):
        text = fragment["text"]
        if fragment["cell"] is not None and len(text) > 1800:
            # Sheet/CSV selectors identify an entire cell; do not generate two
            # competing evidence identities for different spans of that cell.
            raise NativeInputError("native_cell_text_limit")
        for start in range(0, len(text), 1800):
            end = min(start + 1800, len(text))
            exact = text[start:end]
            if not exact.strip():
                continue
            location = anchor(source, fragment, start, end)
            block_id = f"b{len(blocks)}"
            source_map["blocks"][block_id] = location
            if fragment["kind"] == "heading":
                headings = headings[:fragment["level"] - 1] + [exact]
            table_id = fragment["table"]
            if table_id is not None:
                table_anchors.setdefault(table_id, block_id)
            blocks.append(dict(
                block_id=block_id, kind=fragment["kind"], level=fragment["level"],
                text=exact, text_raw=exact, lang=handoff["language_hint"] or "und",
                order=len(blocks), heading_path=list(headings), parent_block_id=None,
                regions=[_region(location, f'/html/body/p[@id="f{i}s{start}"]')],
                char_span=dict(start=offset, end=offset + len(exact)),
                source_reader="native-source/" + source["format"], reader_version=VERSION,
                strength="native_verified", ocr_conf=None,
                flags=["instruction_like"] if instruction_like(exact) else [],
                table_id=table_id if table_anchors.get(table_id) == block_id else None,
                figure_id=None,
            ))
            offset += len(exact) + 1
    for table in source["tables"]:
        table_id = table["table_id"]
        if table_id not in table_anchors:
            continue
        cells = []
        descriptors = table.get("cells")
        if descriptors is None:
            descriptors = [dict(r=f["cell"]["r"], c=f["cell"]["c"], rowspan=1, colspan=1,
                                is_header=source["format"] == "csv" and f["cell"]["r"] == 0,
                                fragment=f) for f in source["fragments"] if f["table"] == table_id]
        for descriptor in descriptors:
            fragment = descriptor.get("fragment")
            location = anchor(source, fragment) if fragment is not None else cell_anchor(source, table, descriptor)
            text = location["quote"]["exact"]
            source_map["cells"][f"{table_id}:{descriptor['r']}:{descriptor['c']}"] = location
            cells.append(dict(
                **{k:descriptor[k] for k in ("r", "c", "rowspan", "colspan", "is_header")},
                text_raw=text, text_norm=unicodedata.normalize("NFC", text),
                bbox=None, bbox_norm=None, row_path=[], col_path=[],
                value_kind="text" if text else "empty", value_num=None,
                unit=None, scale=None, unit_source="unknown", symbol_raw=None,
                missing_reason=None, publisher_status=None,
                locale=handoff["language_hint"] or "und", footnote_refs=[],
                source="native", strength="native_verified", flags=[],
            ))
        tables.append(dict(
            table_id=table_id, block_id=table_anchors[table_id], title=None,
            pages=[], cells=cells, unit_source=None,
            checks=[dict(code="numeric_normalization", status="not_run",
                         detail="Lossless native cells; Q normalization and numeric eligibility pending.")],
        ))
    model = dict(
        schema_version="doc-model/1", document_key=source["artifact_sha256"],
        source={key:handoff[key] for key in ["artifact_sha256", "media_type", "source_url", "captured_at",
                                            "rights_case", "retention", "display"]},
        parse=dict(parse_run_id=str(uuid4()), job_id=run_id, pipeline_version=PIPELINE,
                   started_at=now, finished_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
                   status="text_ready" if blocks else "complete_with_flags", reader_plan=[]),
        languages=[dict(lang=handoff["language_hint"] or "und", share=1)],
        pages=[], blocks=blocks, tables=tables, figures=[],
    )
    validate("doc-model", model)
    return PreparedNative(model, source_map, projected["xhtml"], backend, perf_counter() - started)
