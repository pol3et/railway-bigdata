"""Synthetic source-selection tests; these are never independent human labels."""

import hashlib
import io
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace

import pypdfium2 as pdfium
import pytest
from PIL import Image, ImageDraw
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from railway_engine.documents.images.render import _png
from railway_engine.evaluation.documents import preparation


def pdf_bytes(slot, *, blank=False, text_scan=False, paper="white", borderless=False):
    if slot == "SC1" and not text_scan:
        image = Image.new("RGB", (800, 1100), paper)
        if not blank:
            draw = ImageDraw.Draw(image)
            for y in range(100, 900, 30):
                draw.text((80, y), "SYNTHETIC railway scan 2022", fill="black")
        out = io.BytesIO()
        image.save(out, format="PDF", resolution=150)
        return out.getvalue()
    writer = PdfWriter()
    page = writer.add_blank_page(360, 480)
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
    # A real synthetic grid, with a header and explicit years, not mocked parser output.
    commands = [f"BT /F1 10 Tf 20 460 Td ({slot}) Tj ET"]
    for y, texts in [
        (400, ["Rail km", "2021", "2022"]),
        (370, ["Passenger", "12", "13"]),
        (340, ["Freight", "24", "25"]),
    ]:
        for x, text in zip((25, 125, 225), texts):
            commands.append(f"BT /F1 10 Tf {x} {y} Td ({text}) Tj ET")
    if not borderless:
        for x in (20, 120, 220, 320):
            commands.append(f"{x} 330 m {x} 420 l S")
        for y in (330, 360, 390, 420):
            commands.append(f"20 {y} m 320 {y} l S")
    for y in range(100, 280, 20):
        for x in (20, 205):
            commands.append(f"BT /F1 10 Tf {x} {y} Td (Railway report prose) Tj ET")
    stream = DecodedStreamObject()
    stream.set_data("\n".join(commands).encode())
    page[NameObject("/Contents")] = writer._add_object(stream)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


class Registry:
    """Read-only raw-register stand-in. SQL integration is tested in db/tests/ED."""

    def __init__(self):
        self.artifacts = {}
        self.fetches = {}

    def cursor(self, **kwargs):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute(self, query, params):
        assert query.lstrip().startswith("SELECT")
        if "raw.fetch" in query:
            self.row = self.fetches.get(tuple(params))
        else:
            self.row = self.artifacts.get(params[0])
        return self

    def fetchone(self):
        return self.row


@pytest.fixture
def selection(tmp_path):
    from railway_engine.storage import Storage

    registry = Registry()
    store = SimpleNamespace(root=tmp_path, key=Storage.key)

    def keep(data, media, parent=None):
        sha = hashlib.sha256(data).hexdigest()
        path = tmp_path / Storage.key(sha)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        registry.artifacts[sha] = {
            "sha256": sha,
            "media_type": media,
            "byte_count": len(data),
            "source_artifact_sha": parent,
            "storage_key": Storage.key(sha),
            "artifact_class": "page_image" if parent else "document_original",
        }
        return sha, str(path)

    pages = []
    for slot, spec in preparation.SLOTS.items():
        media = "application/warc" if slot.startswith("WEB") else "application/pdf"
        url = f"https://example.invalid/{slot}"
        if media == "application/warc":
            from warcio.statusandheaders import StatusAndHeaders
            from warcio.warcwriter import WARCWriter

            out = io.BytesIO()
            writer = WARCWriter(out, gzip=False)
            record = writer.create_warc_record(
                url,
                "response",
                payload=io.BytesIO(
                    b"<html><body><p>Railway opening report.</p></body></html>"
                ),
                http_headers=StatusAndHeaders(
                    "200 OK", [("Content-Type", "text/html")], protocol="HTTP/1.1"
                ),
            )
            writer.write_record(record)
            data = out.getvalue()
            preview = Image.new("RGB", (360, 480), "white")
            ImageDraw.Draw(preview).text((10, 10), slot, fill="black")
            image = _png(preview)
        else:
            data = pdf_bytes(slot)
            with pdfium.PdfDocument(data) as pdf:
                page = pdf[0]
                bitmap = page.render(
                    scale=150 / 72, fill_color=(255, 255, 255, 255), draw_annots=True
                )
                image = _png(bitmap.to_pil().convert("RGB"))
                bitmap.close()
                page.close()
        sha, source = keep(data, media)
        image_sha, view = keep(image, "image/png", sha)
        captured = "2026-11-16T00:00:00+00:00"
        registry.fetches[(sha, url, captured)] = {"id": "synthetic-fetch"}
        gold = {
            "page_id": slot,
            "artifact_sha256": sha,
            "page_no": 1,
            "language": spec["languages"][0],
            "page_kind": spec["kinds"][0],
            "pool": "dev",
            "image_sha_view": image_sha,
            "regions": [],
            "cells": [],
            "reading_order": [],
            "human_confirmed": False,
            "confirmed_by": None,
            "confirmed_at": None,
            "revision": 1,
        }
        pages.append(
            {
                "slot": slot,
                "gold": gold,
                "image_path": view,
                "source_path": source,
                "media_type": media,
                "source_url": url,
                "captured_at": captured,
                "publisher_family": "synthetic",
                "source_inspection": {
                    "artifact_sha256": sha,
                    "page_no": 1,
                    "image_sha_view": image_sha,
                    "raster_text": slot == "SC1",
                    "multi_column": slot == "EN2",
                    "chart": slot == "CH1",
                    "numeric_table": slot in {"DE1", "HU1", "HU2", "EN1"},
                    "note": "Synthetic source fixture, not human truth",
                },
            }
        )
    return {"pages": pages}, registry, store


def check(selection):
    value, connection, storage = selection
    return preparation.validate_selection(value, connection=connection, storage=storage)


def test_u1_ten_slots_eight_pdfs_two_native_controls(selection):
    before = deepcopy(selection[0])
    result = check(selection)
    assert result["ready_for_assignment"] is True
    assert result["coverage"] == {
        "target": 10,
        "selected": 10,
        "pdf_targets": 8,
        "native_controls": 2,
        "missing_slots": [],
    }
    assert selection[0] == before
    assert not any(p["gold"]["human_confirmed"] for p in result["pages"])


@pytest.mark.parametrize("missing", [list(range(10)), [2]])
def test_u2_missing_slots_are_explicit(selection, missing):
    selection[0]["pages"] = [
        p for n, p in enumerate(selection[0]["pages"]) if n not in missing
    ]
    result = check(selection)
    assert not result["ready_for_assignment"]
    assert result["coverage"]["target"] == 10
    assert len(result["coverage"]["missing_slots"]) == len(missing)


@pytest.mark.parametrize(
    "mutation",
    [
        "hash",
        "page",
        "image",
        "unregistered",
        "capture",
        "duplicate",
        "chart_as_table",
        "chart_with_table_kind",
        "image_parent",
        "wrong_language",
        "relative_path",
        "oversized",
        "missing_visual_check",
    ],
)
def test_u3_identity_and_source_predicates_refuse(selection, mutation):
    value, registry, _ = selection
    entry = value["pages"][0]
    if mutation == "hash":
        Path(entry["source_path"]).write_bytes(b"changed")
    elif mutation == "page":
        entry["gold"]["page_no"] = 2
    elif mutation == "image":
        Path(entry["image_path"]).write_bytes(b"changed")
    elif mutation == "unregistered":
        registry.artifacts.pop(entry["gold"]["artifact_sha256"])
    elif mutation == "capture":
        entry["captured_at"] = "2020-01-01T00:00:00Z"
    elif mutation == "duplicate":
        value["pages"].append(deepcopy(entry))
    elif mutation == "chart_as_table":
        entry["gold"]["page_kind"] = "mixed"
    elif mutation == "chart_with_table_kind":
        entry["source_inspection"]["numeric_table"] = False
    elif mutation == "image_parent":
        registry.artifacts[entry["gold"]["image_sha_view"]]["source_artifact_sha"] = (
            "f" * 64
        )
    elif mutation == "wrong_language":
        entry["gold"]["language"] = "hu"
    elif mutation == "relative_path":
        entry["source_path"] = "relative.pdf"
    elif mutation == "oversized":
        registry.artifacts[entry["gold"]["artifact_sha256"]]["byte_count"] = 100_000_001
    elif mutation == "missing_visual_check":
        next(p for p in value["pages"] if p["slot"] == "SC1").pop("source_inspection")
    result = check(selection)
    assert not result["ready_for_assignment"]
    assert result["unresolved"]


@pytest.mark.parametrize("blank,text_scan", [(True, False), (False, True)])
def test_u4_blank_or_text_backed_scan_is_rejected(blank, text_scan):
    with pytest.raises(ValueError):
        preparation.inspect_pdf_page(
            pdf_bytes("SC1", blank=blank, text_scan=text_scan), 1, "SC1"
        )


def test_u4_aged_paper_is_not_treated_as_solid_ink():
    details = preparation.inspect_pdf_page(
        pdf_bytes("SC1", paper=(185, 170, 135)), 1, "SC1"
    )
    assert details["text_characters"] == 0
    assert details["raster_share"] > 0.9
    with pytest.raises(ValueError, match="blank"):
        preparation.inspect_pdf_page(
            pdf_bytes("SC1", blank=True, paper=(185, 170, 135)), 1, "SC1"
        )


def test_header_rules_are_not_required_on_every_table_row():
    result = preparation.inspect_pdf_page(pdf_bytes("HU1", borderless=True), 1, "HU1")
    assert result["numeric_tables"] > 0


def test_wrong_physical_image_even_with_valid_parent(selection):
    value, registry, _storage = selection
    first, second = value["pages"][:2]
    first["gold"]["image_sha_view"] = second["gold"]["image_sha_view"]
    first["image_path"] = second["image_path"]
    registry.artifacts[first["gold"]["image_sha_view"]]["source_artifact_sha"] = first[
        "gold"
    ]["artifact_sha256"]
    assert not check(selection)["ready_for_assignment"]


def test_u8_selection_is_not_confirmation_and_strips_annotations(selection):
    entry = selection[0]["pages"][0]
    entry["gold"].update(
        human_confirmed=True,
        confirmed_by="00000000-0000-0000-0000-000000000001",
        confirmed_at="2026-11-16T00:00:00Z",
    )
    result = check(selection)
    assert result["ready_for_assignment"]
    assert not result["pages"][0]["gold"]["human_confirmed"]
    assert result["pages"][0]["gold"]["confirmed_by"] is None
