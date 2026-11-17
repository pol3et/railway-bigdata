"""Synthetic structural grids and OCR transcripts, never labelled course data."""

import copy
import hashlib
import io
import json
from pathlib import Path

import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

ROOT = Path(__file__).resolve().parents[3]


@pytest.fixture(scope="session")
def ocr_container():
    import os

    from .ocr_support import OCRUnavailable, ocr_container as managed_ocr

    # Catch only setup failures. Never translate a failed scan/assertion to skip.
    manager = managed_ocr(os.environ)
    try:
        name = manager.__enter__()
    except OCRUnavailable as exc:
        print(str(exc), flush=True)
        pytest.skip(str(exc))
    try:
        yield name
    finally:
        manager.__exit__(None, None, None)


def cell(r, c, text, *, header=False, row_path=(), col_path=()):
    return {
        "r": r,
        "c": c,
        "rowspan": 1,
        "colspan": 1,
        "text_raw": text,
        "text_norm": text,
        "is_header": header,
        "bbox": [c * 100 + 10, r * 25 + 10, c * 100 + 95, r * 25 + 30],
        "bbox_norm": [
            (c * 100 + 10) / 600,
            (r * 25 + 10) / 800,
            (c * 100 + 95) / 600,
            (r * 25 + 30) / 800,
        ],
        "row_path": list(row_path),
        "col_path": list(col_path),
        "value_kind": "text",
        "value_num": None,
        "unit": None,
        "scale": None,
        "unit_source": "unknown",
        "symbol_raw": None,
        "missing_reason": None,
        "publisher_status": None,
        "locale": "und",
        "footnote_refs": [],
        "source": "text_layer",
        "strength": "text_layer_unchecked",
        "flags": [],
    }


@pytest.fixture
def make_draft():
    examples = json.loads((ROOT / "contracts/examples/manifest.json").read_text())[
        "examples"
    ]
    template = next(x["instance"] for x in examples if x["name"] == "doc_model")

    def make(rows, title="EUR"):
        draft = copy.deepcopy(template)
        draft["source"]["media_type"] = "application/pdf"
        draft["pages"] = [
            {
                "page_no": 1,
                "page_label": None,
                "width_pt": 600,
                "height_pt": 800,
                "rotation": 0,
                "images": {"thumb_sha256": None, "view_sha256": None},
                "signals": {
                    "text_chars": 100,
                    "garbled_share": 0,
                    "image_share": 0,
                    "vector_paths": 0,
                    "lang": "de",
                    "lang_conf": 1,
                },
                "ocr": None,
                "route": {"reader": "structural", "escalations": []},
                "status": "accepted",
                "text_available": True,
            }
        ]
        draft["tables"] = [
            {
                "table_id": "table-1",
                "block_id": "block-1",
                "title": title,
                "pages": [1],
                "cells": [
                    cell(r, c, text, header=(r == 0 or c == 0))
                    for r, row in enumerate(rows)
                    for c, text in enumerate(row)
                ],
                "checks": [],
                "unit_source": None,
            }
        ]
        text = "\n".join(" ".join(row) for row in rows)
        draft["blocks"] = [
            {
                "block_id": "block-1",
                "kind": "table",
                "level": None,
                "text": text,
                "text_raw": text,
                "lang": "de",
                "order": 0,
                "heading_path": [],
                "parent_block_id": None,
                "regions": [
                    {
                        "kind": "pdf",
                        "page_no": 1,
                        "bbox": [0, 0, 600, 800],
                        "bbox_norm": [0, 0, 1, 1],
                        "coord": "top_left",
                    }
                ],
                "char_span": {"start": 0, "end": len(text)},
                "source_reader": "structural",
                "reader_version": "synthetic/1",
                "strength": "text_layer_verified",
                "ocr_conf": None,
                "flags": [],
                "table_id": "table-1",
                "figure_id": None,
            }
        ]
        return draft

    return make


class MemoryStorage:
    """Unit-only R stand-in; database tests use actual Storage."""

    def __init__(self, data=b""):
        self.data = {hashlib.sha256(data).hexdigest(): data}
        self.metadata = []

    def open(self, sha, options):
        return io.BytesIO(self.data[sha])

    def put(self, stream, metadata):
        data = stream.read()
        sha = hashlib.sha256(data).hexdigest()
        self.data[sha] = data
        self.metadata.append(metadata)
        return {"sha256": sha, "byte_count": len(data)}


def synthetic_pdf(text=""):
    writer = PdfWriter()
    page = writer.add_blank_page(600, 800)
    if text:
        font = writer._add_object(
            DictionaryObject(
                {
                    NameObject("/Type"): NameObject("/Font"),
                    NameObject("/Subtype"): NameObject("/Type1"),
                    NameObject("/BaseFont"): NameObject("/Helvetica"),
                }
            )
        )
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 110 750 Td ({text}) Tj ET".encode())
        page[NameObject("/Contents")] = writer._add_object(stream)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@pytest.fixture
def ocr_config():
    return {
        "engine": "tesseract",
        "version": "recorded/1",
        "languages": ["hun", "deu", "eng"],
        "dpi": 300,
    }
