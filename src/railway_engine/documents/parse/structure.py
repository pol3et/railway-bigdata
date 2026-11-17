"""Assemble C's complete document model from grounded structural output."""

import hashlib
import io
import itertools
import time
import unicodedata
from collections import Counter
from copy import deepcopy
from datetime import UTC, datetime
from uuid import uuid4

from .contracts import validate
from .readers import DoclingReader, ReaderUnavailable
from .safety import instruction_like, language

PIPELINE_VERSION = "document-structure/1"
KIND = {
    "title": "heading",
    "section_header": "heading",
    "text": "paragraph",
    "paragraph": "paragraph",
    "list_item": "list_item",
    "caption": "caption",
    "footnote": "footnote",
    "page_header": "page_header",
    "page_footer": "page_footer",
    "formula": "formula",
    "form_field": "form_field",
    "table": "table",
    "picture": "figure",
}


def interleaved_columns(boxes, width):
    """Flag repeated left/right alternation, excluding full-width headings."""
    bands = [
        0 if box[2] < width * 0.48 else 1
        for box in boxes
        if box[2] < width * 0.48 or box[0] > width * 0.52
    ]
    if len(bands) < 4 or len(set(bands)) < 2:
        return False
    # One switch is ordinary column order; repeated switching is suspicious.
    return (sum(a != b for a, b in itertools.pairwise(bands)) - 1) / len(bands) > 0.2


def raw_cells(item, geometry, locale):
    """Carry structural cells to Q without interpreting any numeric text."""
    result = []
    for cell in item.get("data", {}).get("table_cells", []):
        box = cell.get("bbox")
        bbox, norm = (
            (None, None)
            if box is None
            else geometry.box(
                [box["l"], box["t"], box["r"], box["b"]],
                box.get("coord_origin", "TOPLEFT"),
            )
        )
        r, c = cell["start_row_offset_idx"], cell["start_col_offset_idx"]
        value = cell.get("text", "")
        result.append(
            {
                "r": r,
                "c": c,
                "rowspan": cell["end_row_offset_idx"] - r,
                "colspan": cell["end_col_offset_idx"] - c,
                "text_raw": value,
                "text_norm": unicodedata.normalize("NFC", value),
                "is_header": bool(cell.get("column_header") or cell.get("row_header")),
                "bbox": bbox,
                "bbox_norm": norm,
                "row_path": [],
                "col_path": [],
                "value_kind": "text" if value else "empty",
                "value_num": None,
                "unit": None,
                "scale": None,
                "unit_source": "unknown",
                "symbol_raw": None,
                "missing_reason": None,
                "publisher_status": None,
                "locale": locale,
                "footnote_refs": [],
                "source": "text_layer",
                "strength": "text_layer_unchecked",
                "flags": [],
            }
        )
    return result


def boxes_ground_text(value, page, regions, geometry):
    """Require the quoted words to lie in the cited regions, not just the page."""
    selected = []
    for word in page.extract_words():
        try:
            box, _ = geometry.box(
                [word["x0"], word["top"], word["x1"], word["bottom"]], "PDFPLUMBER"
            )
        except ValueError:
            continue  # Word outside the visible CropBox.
        x, y = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        if any(
            r["bbox"][0] - 0.5 <= x <= r["bbox"][2] + 0.5
            and r["bbox"][1] - 0.5 <= y <= r["bbox"][3] + 0.5
            for r in regions
        ):
            selected.append(unicodedata.normalize("NFC", word["text"]))
    return " ".join(value.split()) in " ".join(selected)


def utcnow():
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def ordered_items(export):
    """Follow Docling's body tree; arrays alone are grouped by item class."""
    seen = set()

    def visit(ref):
        if ref in seen:
            raise ValueError("cyclic or repeated structural item")
        seen.add(ref)
        parts = ref.split("/")
        if (
            len(parts) != 3
            or parts[0] != "#"
            or parts[1] not in {"texts", "tables", "pictures", "groups"}
        ):
            raise ValueError("unsupported local structural reference")
        item = export[parts[1]][int(parts[2])]
        if parts[1] != "groups":
            yield item
        for child in item.get("children", []):
            yield from visit(child["$ref"])

    furniture = []
    for child in export.get("furniture", {}).get("children", []):
        furniture.extend(visit(child["$ref"]))
    yield from (item for item in furniture if item.get("label") == "page_header")
    for child in export.get("body", {}).get("children", []):
        yield from visit(child["$ref"])
    yield from (item for item in furniture if item.get("label") != "page_header")


class DocumentParser:
    def __init__(
        self,
        storage,
        handoff,
        *,
        run_id,
        reader=None,
        geometry=None,
        artifacts_path=None,
        scan_reader=None,
        ocr_config=None,
    ):
        validate("handoff", handoff)
        self.storage, self.handoff, self.run_id = (
            storage,
            deepcopy(handoff),
            str(run_id),
        )
        self.reader, self.geometry, self.artifacts_path = (
            reader,
            geometry,
            artifacts_path,
        )
        self.scan_reader, self.ocr_config = scan_reader, ocr_config
        self.measurements = {}

    def parse_structure(self, artifact_sha, hints, policy):
        validate(
            "internal-ports",
            {"artifact_sha": artifact_sha, "hints": hints, "policy": policy},
            "ParseStructureRequest",
        )
        if artifact_sha != self.handoff["artifact_sha256"]:
            raise ValueError("artifact differs from handoff")
        if (hints["media_type"] or self.handoff["media_type"]) != "application/pdf":
            raise ValueError(
                "E only parses PDF; native/news readers have separate owners"
            )
        if self.handoff["retention"] != "original_bytes":
            raise ValueError("unsupported retention: no full-text publication")
        started, timer = utcnow(), time.monotonic()
        with self.storage.open(
            artifact_sha,
            {
                "purpose": "parse",
                "evidence_id": None,
                "actor_context": self.handoff["context"],
            },
        ) as stream:
            data = stream.read(100_000_001)
        if len(data) > 100_000_000:
            raise ValueError("document byte limit")
        if hashlib.sha256(data).hexdigest() != artifact_sha:
            raise ValueError("artifact hash mismatch")
        import pdfplumber
        from pypdf import PdfReader

        physical = PdfReader(io.BytesIO(data))
        if physical.is_encrypted:
            raise ValueError("encrypted document unavailable")
        if len(physical.pages) > 10000:
            raise ValueError("document page limit")
        wanted = set(hints["page_range"] or range(1, len(physical.pages) + 1))
        if not wanted <= set(range(1, len(physical.pages) + 1)):
            raise ValueError("page range exceeds document")
        source = {
            k: self.handoff[k]
            for k in (
                "artifact_sha256",
                "media_type",
                "source_url",
                "captured_at",
                "retention",
                "display",
                "rights_case",
            )
        }
        draft = {
            "schema_version": "doc-model/1",
            "document_key": artifact_sha,
            "source": source,
            "parse": {
                "parse_run_id": str(uuid4()),
                "job_id": self.run_id,
                "pipeline_version": PIPELINE_VERSION,
                "started_at": started,
                "finished_at": None,
                "status": "reading",
                "reader_plan": [],
            },
            "languages": [],
            "pages": [],
            "blocks": [],
            "tables": [],
            "figures": [],
        }
        reader_error = None
        if self.reader is None:
            try:
                self.reader = DoclingReader(self.artifacts_path)
            except ReaderUnavailable:
                reader_error = "structural_reader_unavailable"
        self.measurements = {
            "character_count": 0,
            "quote_samples": [],
            "failed_pages": 0,
            "unreadable_pages": 0,
            "page_errors": [],
        }
        heading_stack = []
        heading_ids = []
        offset = 0
        shares = Counter()
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            for no, raw_page in enumerate(physical.pages, 1):
                geometry = self._geometry(raw_page)
                page = {
                    "page_no": no,
                    "page_label": None,
                    "width_pt": geometry.width,
                    "height_pt": geometry.height,
                    "rotation": geometry.rotation,
                    "images": {"thumb_sha256": None, "view_sha256": None},
                    "signals": {
                        "text_chars": 0,
                        "garbled_share": 0,
                        "image_share": 0,
                        "vector_paths": 0,
                        "lang": hints["language_hint"] or "und",
                        "lang_conf": 0,
                    },
                    "ocr": None,
                    "route": {"reader": "structural", "escalations": []},
                    "status": "needs_review",
                    "text_available": False,
                }
                draft["pages"].append(page)
                reason = "text_layer_structure"
                version = getattr(self.reader, "version", "unavailable")
                before = (
                    len(draft["blocks"]),
                    len(draft["tables"]),
                    len(draft["figures"]),
                    offset,
                    heading_stack.copy(),
                    shares.copy(),
                    len(self.measurements["quote_samples"]),
                    heading_ids.copy(),
                )
                try:
                    if no not in wanted:
                        page["route"]["escalations"].append("page_not_requested")
                        continue
                    remaining = policy["deadline_s"] - (time.monotonic() - timer)
                    if remaining <= 0:
                        raise TimeoutError("document_deadline")
                    textpage = pdf.pages[no - 1]
                    text = unicodedata.normalize("NFC", textpage.extract_text() or "")
                    lang, conf = language(text, hints["language_hint"])
                    image_area = sum(
                        max(0, i["x1"] - i["x0"]) * max(0, i["bottom"] - i["top"])
                        for i in textpage.images
                    )
                    bad = sum(
                        ch == "\ufffd" or "\ue000" <= ch <= "\uf8ff" for ch in text
                    )
                    page["signals"] = {
                        "text_chars": len(text),
                        "garbled_share": bad / max(1, len(text)),
                        "image_share": min(
                            1, image_area / (geometry.width * geometry.height)
                        ),
                        "vector_paths": len(textpage.curves),
                        "lang": lang,
                        "lang_conf": conf,
                    }
                    self.measurements["character_count"] += len(text)
                    if not text.strip() or page["signals"]["garbled_share"] > 0.02:
                        page["route"] = {
                            "reader": "ocr",
                            "escalations": ["ocr_provider_required"],
                        }
                        if self.scan_reader and policy["max_rung"] in {
                            "R3",
                            "R4",
                            "R5",
                        }:
                            scan = self.scan_reader(artifact_sha, no, self.ocr_config)
                            validate("internal-ports", scan, "ScanPageResult")
                            if scan["status"] == "failed":
                                raise ValueError("OCR page failed")
                            if (
                                scan["status"] != "unsupported_reader"
                                and scan["blocks"]
                            ):
                                if (
                                    scan["mean_conf"] is None
                                    or scan["word_artifact_sha"] is None
                                ):
                                    raise ValueError(
                                        "OCR output lacks confidence or registered words"
                                    )
                                page["ocr"] = {
                                    "engine": self.ocr_config["engine"],
                                    "langs": "+".join(self.ocr_config["languages"]),
                                    "mean_word_conf": scan["mean_conf"],
                                    "words_artifact_sha256": scan["word_artifact_sha"],
                                }
                                page["route"]["escalations"] = []
                                page["status"] = scan["status"]
                                if scan["mean_conf"] < 70:
                                    page["status"] = "needs_review"
                                    page["route"]["escalations"].append(
                                        "low_ocr_confidence"
                                    )
                                for proposed in scan["blocks"]:
                                    block = deepcopy(proposed)
                                    if any(
                                        r["kind"] != "pdf" or r["page_no"] != no
                                        for r in block["regions"]
                                    ):
                                        raise ValueError(
                                            "OCR region belongs to another page"
                                        )
                                    order = len(draft["blocks"])
                                    block.update(
                                        block_id=hashlib.sha256(
                                            f"{artifact_sha}:{PIPELINE_VERSION}:{no}:{order}".encode()
                                        ).hexdigest(),
                                        order=order,
                                        source_reader="ocr",
                                        strength="ocr_read",
                                        ocr_conf=scan["mean_conf"] / 100,
                                        char_span={
                                            "start": offset,
                                            "end": offset + len(block["text"]),
                                        },
                                    )
                                    if (
                                        scan["mean_conf"] < 70
                                        and "low_ocr_confidence" not in block["flags"]
                                    ):
                                        block["flags"].append("low_ocr_confidence")
                                    if (
                                        instruction_like(block["text"])
                                        and "instruction_like" not in block["flags"]
                                    ):
                                        block["flags"].append("instruction_like")
                                    draft["blocks"].append(block)
                                    offset += len(block["text"]) + 1
                                    shares[block["lang"]] += len(block["text"])
                                page["text_available"] = any(
                                    b["text"] for b in scan["blocks"]
                                )
                                version = (
                                    self.ocr_config["engine"]
                                    + "/"
                                    + self.ocr_config["version"]
                                )
                        if policy["max_rung"] in {"R4", "R5"}:
                            page["route"]["escalations"].append(
                                "future_rung_unavailable"
                            )
                        reason = "no_usable_text_layer"
                        continue
                    if policy["max_rung"] == "R0":
                        page["route"]["escalations"].append("native_reader_unavailable")
                        continue
                    if reader_error or policy["max_rung"] == "R1":
                        items = self._plain_items(textpage, no)
                        page["route"] = {
                            "reader": "text_layer",
                            "escalations": [reader_error] if reader_error else [],
                        }
                        version = "pdfplumber/" + __import__(
                            "importlib.metadata", fromlist=["version"]
                        ).version("pdfplumber")
                    else:
                        export = self.reader.read_page(data, no, remaining)
                        items = list(ordered_items(export))
                    page["status"] = "accepted" if not reader_error else "needs_review"
                    for item in items:
                        kind = KIND.get(item.get("label"), "paragraph")
                        raw = item.get("text", item.get("orig", ""))
                        if kind == "table" and not raw:
                            raw = "\n".join(
                                c.get("text", "")
                                for c in item.get("data", {}).get("table_cells", [])
                            )
                        value = unicodedata.normalize("NFC", raw)
                        if not value and kind not in {"figure", "table"}:
                            continue
                        regions = []
                        for prov in item.get("prov", []):
                            if prov["page_no"] != no:
                                continue
                            box = prov["bbox"]
                            coords = [box["l"], box["t"], box["r"], box["b"]]
                            bbox, bbox_norm = geometry.box(
                                coords, box.get("coord_origin", "TOPLEFT")
                            )
                            regions.append(
                                {
                                    "kind": "pdf",
                                    "page_no": no,
                                    "bbox": bbox,
                                    "bbox_norm": bbox_norm,
                                    "coord": "top_left",
                                }
                            )
                        if not regions:
                            page["status"] = "needs_review"
                            page["route"]["escalations"].append("missing_locator")
                            continue
                        # Ambiguous or changed characters never receive verified strength.
                        matched = (
                            bool(value)
                            and " ".join(text.split()).count(" ".join(value.split())) == 1
                            and boxes_ground_text(value, textpage, regions, geometry)
                        )
                        flags = []
                        if instruction_like(value):
                            flags.append("instruction_like")
                        if not matched and value:
                            page["status"] = "needs_review"
                            if (
                                "quote_not_unique_or_mismatched"
                                not in page["route"]["escalations"]
                            ):
                                page["route"]["escalations"].append(
                                    "quote_not_unique_or_mismatched"
                                )
                        ordinal = len(draft["blocks"])
                        block_id = hashlib.sha256(
                            f"{artifact_sha}:{PIPELINE_VERSION}:{no}:{ordinal}".encode()
                        ).hexdigest()
                        level = (
                            max(1, min(64, int(item.get("level", 1))))
                            if kind == "heading"
                            else None
                        )
                        parent = heading_ids[-1] if heading_ids else None
                        if kind == "heading":
                            heading_stack = heading_stack[: level - 1] + [value[:2000]]
                            heading_ids = heading_ids[: level - 1]
                            parent = heading_ids[-1] if heading_ids else None
                            heading_ids.append(block_id)
                        block_lang, _ = language(value, hints["language_hint"])
                        block = {
                            "block_id": block_id,
                            "kind": kind,
                            "level": level,
                            "text": value,
                            "text_raw": raw,
                            "lang": block_lang,
                            "order": ordinal,
                            "heading_path": heading_stack.copy(),
                            "parent_block_id": parent,
                            "regions": regions,
                            "char_span": {"start": offset, "end": offset + len(value)},
                            "source_reader": page["route"]["reader"],
                            "reader_version": version,
                            "strength": "text_layer_verified"
                            if matched
                            else "text_layer_unchecked",
                            "ocr_conf": None,
                            "flags": flags,
                            "table_id": None,
                            "figure_id": None,
                        }
                        if kind == "table":
                            block["table_id"] = block_id
                            draft["tables"].append(
                                {
                                    "table_id": block_id,
                                    "block_id": block_id,
                                    "title": None,
                                    "pages": [no],
                                    "cells": raw_cells(
                                        item, geometry, hints["language_hint"] or "und"
                                    ),
                                    "checks": [
                                        {
                                            "code": "table_normalization",
                                            "status": "not_run",
                                            "detail": "Q provider required",
                                        }
                                    ],
                                    "unit_source": None,
                                }
                            )
                        if kind == "figure":
                            block["figure_id"] = block_id
                            draft["figures"].append(
                                {
                                    "figure_id": block_id,
                                    "block_id": block_id,
                                    "kind": "unknown",
                                    "kind_source": "reader",
                                    "regions": regions,
                                    "caption_block_id": None,
                                    "crop_sha256": None,
                                    "description": None,
                                    "description_strength": None,
                                    "points": [],
                                }
                            )
                        if (
                            kind == "caption"
                            and draft["figures"]
                            and draft["figures"][-1]["regions"][0]["page_no"] == no
                        ):
                            draft["figures"][-1]["caption_block_id"] = block_id
                        draft["blocks"].append(block)
                        offset += len(value) + 1
                        shares[block_lang] += len(value)
                        page["text_available"] |= bool(value)
                        if len(self.measurements["quote_samples"]) < 20 and value:
                            self.measurements["quote_samples"].append(
                                {
                                    "page_no": no,
                                    "block_id": block_id,
                                    "quote": value,
                                    "matched": matched,
                                    "match_count": text.count(value),
                                }
                            )
                    if not page["text_available"]:
                        page["status"] = "needs_review"
                        page["route"]["escalations"].append("structural_text_empty")
                    elif (
                        any(
                            b["flags"]
                            for b in draft["blocks"]
                            if b["regions"][0]["page_no"] == no
                        )
                        and page["status"] == "accepted"
                    ):
                        page["status"] = "accepted_with_flags"
                    local = draft["blocks"][before[0] :]
                    if interleaved_columns(
                        [b["regions"][0]["bbox"] for b in local], geometry.width
                    ):
                        page["status"] = "needs_review"
                        page["route"]["escalations"].append("reading_order_uncertain")
                        for block in local:
                            block["flags"].append("reading_order_uncertain")
                except Exception:  # noqa: BLE001 - isolate malformed page/parser failures
                    # A page is the isolation boundary. Failed-page metadata must
                    # never coexist with partially assembled, answer-eligible text.
                    del draft["blocks"][before[0] :]
                    del draft["tables"][before[1] :]
                    del draft["figures"][before[2] :]
                    offset, heading_stack, shares = before[3:6]
                    heading_ids = before[7]
                    del self.measurements["quote_samples"][before[6] :]
                    page["text_available"] = False
                    page["status"] = "failed"
                    page["route"]["escalations"].append("page_reader_failed")
                    self.measurements["page_errors"].append(
                        {"page_no": no, "code": "page_reader_failed"}
                    )
                finally:
                    page["route"]["escalations"] = list(
                        dict.fromkeys(page["route"]["escalations"])
                    )
                    draft["parse"]["reader_plan"].append(
                        {
                            "page_no": no,
                            "reader": page["route"]["reader"],
                            "reader_version": version,
                            "reason": reason,
                            "escalated_from": None,
                        }
                    )
        total = sum(shares.values())
        draft["languages"] = (
            [
                {"lang": lang, "share": count / total}
                for lang, count in shares.most_common()
            ]
            if total
            else []
        )
        draft["parse"].update(
            finished_at=utcnow(),
            status="text_ready" if draft["blocks"] else "complete_with_flags",
        )
        self.measurements.update(
            failed_pages=sum(p["status"] == "failed" for p in draft["pages"]),
            unreadable_pages=sum(not p["text_available"] for p in draft["pages"]),
            seconds=time.monotonic() - timer,
        )
        validate("doc-model", draft)
        return draft

    def _geometry(self, page):
        if self.geometry:
            return self.geometry(page)
        from .geometry import page_geometry

        return page_geometry(page)

    @staticmethod
    def _plain_items(page, no):
        return [
            {
                "label": "text",
                "text": line["text"],
                "prov": [
                    {
                        "page_no": no,
                        "bbox": {
                            "l": line["x0"],
                            "t": line["top"],
                            "r": line["x1"],
                            "b": line["bottom"],
                            "coord_origin": "PDFPLUMBER",
                        },
                    }
                ],
            }
            for line in page.extract_text_lines()
        ]
