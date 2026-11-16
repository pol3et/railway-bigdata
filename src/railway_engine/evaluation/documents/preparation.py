"""Check registered source selections before issuing a blind page assignment.

Selection is not truth: source inspection records concern layout and suitability,
never expected cells or reader predictions. Only H's assigned return confirms gold.
"""

import argparse
import hashlib
import io
import json
import os
from contextlib import closing
from copy import deepcopy
from datetime import datetime
from pathlib import Path

from psycopg.rows import dict_row

from railway_engine.documents.images.render import _PDFIUM_LOCK, _png
from railway_engine.documents.parse.contracts import validate

from .labels import load_json

SLOTS = {
    "DE1": {"languages": ["de"], "kinds": ["table"]},
    "DE2": {"languages": ["de"], "kinds": ["text", "mixed"]},
    "HU1": {"languages": ["hu"], "kinds": ["table"]},
    "HU2": {"languages": ["hu"], "kinds": ["table"]},
    "EN1": {"languages": ["en"], "kinds": ["table"]},
    "EN2": {"languages": ["en"], "kinds": ["text", "mixed"]},
    "SC1": {"languages": ["de", "hu", "en"], "kinds": ["scan"]},
    "CH1": {"languages": ["hu", "de", "en"], "kinds": ["mixed"]},
    "WEB1": {"languages": ["de", "hu", "en"], "kinds": ["text", "mixed"]},
    "WEB2": {"languages": ["de", "hu", "en"], "kinds": ["text", "mixed"]},
}
BYTE_LIMIT = 100_000_000
PIXEL_LIMIT = 40_000_000


def inspect_pdf_page(data, page_no, slot):
    """Inspect source geometry, not outputs of either evaluated reader.

    Raster coverage and a missing text layer are necessary, not sufficient, for
    a genuine scan. A source-bound visual inspection must also attest raster text.
    """
    import math
    import re

    import pdfplumber
    import pypdfium2 as pdfium
    from PIL import ImageStat

    if len(data) > BYTE_LIMIT:
        raise ValueError("source_limit")
    if isinstance(page_no, bool) or not isinstance(page_no, int) or page_no < 1:
        raise ValueError("physical_page")
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        if not 1 <= len(pdf.pages) <= 10000 or page_no > len(pdf.pages):
            raise ValueError("physical_page")
        page = pdf.pages[page_no - 1]
        text = page.extract_text() or ""
        raster_share = max(
            (
                max(0, min(i["x1"], page.bbox[2]) - max(i["x0"], page.bbox[0]))
                * max(0, min(i["bottom"], page.bbox[3]) - max(i["top"], page.bbox[1]))
                / (page.width * page.height)
                for i in page.images
                if min(i["srcsize"]) >= 600
            ),
            default=0,
        )
        numeric_tables = 0
        if slot in {"DE1", "HU1", "HU2", "EN1"}:
            for settings in (
                {},
                {"vertical_strategy": "text", "horizontal_strategy": "text"},
            ):
                for table in page.extract_tables(settings):
                    if len(table) >= 2 and len(table[0]) >= 2:
                        values = [c for row in table[1:] for c in row if c]
                        numeric_tables += (
                            sum(bool(re.search(r"\d", c)) for c in values) >= 2
                        )
                if numeric_tables:
                    break
            if not numeric_tables:
                raise ValueError("numeric_table_not_found")
        if slot == "SC1" and (text.strip() or raster_share < 0.5):
            raise ValueError("not_image_only_scan")
        if slot != "SC1" and not text.strip():
            raise ValueError("text_layer_missing")
        details = {
            "text_characters": len(text),
            "raster_share": raster_share,
            "numeric_tables": numeric_tables,
            "physical_page": page_no,
        }
    # Reproduce D's full-page 150-dpi view. A registered image of another page
    # or a legacy 108-dpi preview must not enter the assignment.
    with _PDFIUM_LOCK, pdfium.PdfDocument(data) as pdf:
        pdf.init_forms()
        with closing(pdf[page_no - 1]) as page:
            width, height = page.get_size()
            if math.ceil(width * 150 / 72) * math.ceil(height * 150 / 72) > PIXEL_LIMIT:
                raise ValueError("image_pixel_limit")
            with (
                closing(
                    page.render(
                        scale=150 / 72,
                        fill_color=(255, 255, 255, 255),
                        draw_annots=True,
                    )
                ) as bitmap,
                bitmap.to_pil().convert("RGB") as image,
            ):
                if slot == "SC1":
                    with image.convert("L") as gray:
                        histogram = gray.histogram()
                        pixels = image.width * image.height
                        cumulative = 0
                        for paper, count in enumerate(histogram):
                            cumulative += count
                            if cumulative >= 0.9 * pixels:
                                break
                        # Historical paper is often yellow/grey. Measure ink
                        # relative to its background, not an assumed white.
                        ink = sum(histogram[: max(0, paper - 40)]) / pixels
                        if (
                            not 0.001 <= ink <= 0.8
                            or ImageStat.Stat(gray).stddev[0] < 3
                        ):
                            raise ValueError("blank_or_nontext_scan")
                details["image_sha_view"] = hashlib.sha256(_png(image)).hexdigest()
    return details


def _registered_bytes(connection, storage, sha, path, media_type, *, parent=None):
    with connection.cursor(row_factory=dict_row) as cursor:
        row = cursor.execute(
            "SELECT * FROM raw.artifact WHERE sha256=%s", (sha,)
        ).fetchone()
    if row is None:
        raise ValueError("unregistered_artifact")
    if row["media_type"] != media_type or row["byte_count"] > BYTE_LIMIT:
        raise ValueError("artifact_type_or_limit")
    if parent is not None and (
        row["source_artifact_sha"] != parent or row["artifact_class"] != "page_image"
    ):
        raise ValueError("image_lineage")
    path = Path(path)
    canonical = Path(storage.root) / storage.key(sha)
    if not path.is_absolute() or path.resolve() != canonical.resolve():
        raise ValueError("canonical_path_required")
    if path.stat().st_size != row["byte_count"]:
        raise ValueError("artifact_size")
    with path.open("rb") as stream:
        data = stream.read(BYTE_LIMIT + 1)
    if len(data) > BYTE_LIMIT or hashlib.sha256(data).hexdigest() != sha:
        raise ValueError("artifact_hash")
    return data


def _visual_check(entry, feature):
    inspection = entry.get("source_inspection", {})
    gold = entry["gold"]
    if any(
        inspection.get(k) != gold[k]
        for k in ("artifact_sha256", "page_no", "image_sha_view")
    ):
        raise ValueError("source_inspection_unbound")
    if inspection.get(feature) is not True or not inspection.get("note", "").strip():
        raise ValueError("source_inspection_required")


def validate_selection(selection, *, connection, storage):
    """Return checked blind inputs and explicit unresolved slots; never assign.

    The connection needs read access to raw.artifact/raw.fetch. No roles are
    granted, no predictions are loaded, and publication is not a prerequisite.
    """
    entries = selection.get("pages", [])
    if not isinstance(entries, list) or len(entries) > 10:
        return {
            "pages": [],
            "ready_for_assignment": False,
            "coverage": {
                "target": 10,
                "selected": 0,
                "pdf_targets": 0,
                "native_controls": 0,
                "missing_slots": list(SLOTS),
            },
            "unresolved": [{"slot": None, "reason": "selection_size"}],
        }
    checked, unresolved, seen_slots, seen_pages, seen_sources = (
        [],
        [],
        set(),
        set(),
        set(),
    )
    for original in entries:
        slot = original.get("slot") if isinstance(original, dict) else None
        try:
            if slot not in SLOTS or slot in seen_slots:
                raise ValueError("unknown_or_duplicate_slot")
            seen_slots.add(slot)
            entry = deepcopy(original)
            gold = entry["gold"]
            # Never carry prior annotations or confirmation into a blind bundle.
            gold.update(
                regions=[],
                cells=[],
                reading_order=[],
                human_confirmed=False,
                confirmed_by=None,
                confirmed_at=None,
                pool="dev",
            )
            validate("page-gold", gold)
            identity = (gold["artifact_sha256"], gold["page_no"])
            if gold["page_id"] in seen_pages or identity in seen_sources:
                raise ValueError("duplicate_page")
            seen_pages.add(gold["page_id"])
            seen_sources.add(identity)
            if (
                gold["language"] not in SLOTS[slot]["languages"]
                or gold["page_kind"] not in SLOTS[slot]["kinds"]
            ):
                raise ValueError("slot_language_or_kind")
            media = "application/warc" if slot.startswith("WEB") else "application/pdf"
            if entry["media_type"] != media or not entry["publisher_family"].strip():
                raise ValueError("source_predicate")
            captured = datetime.fromisoformat(entry["captured_at"])
            if captured.tzinfo is None:
                raise ValueError("capture_timezone")
            with connection.cursor(row_factory=dict_row) as cursor:
                fetch = cursor.execute(
                    "SELECT id FROM raw.fetch WHERE artifact_sha=%s AND requested_uri=%s AND captured_at=%s AND outcome<>'failed'",
                    (
                        gold["artifact_sha256"],
                        entry["source_url"],
                        entry["captured_at"],
                    ),
                ).fetchone()
            if fetch is None:
                raise ValueError("capture_not_registered")
            data = _registered_bytes(
                connection,
                storage,
                gold["artifact_sha256"],
                entry["source_path"],
                media,
            )
            _registered_bytes(
                connection,
                storage,
                gold["image_sha_view"],
                entry["image_path"],
                "image/png",
                parent=gold["artifact_sha256"],
            )
            if media == "application/pdf":
                inspected = inspect_pdf_page(data, gold["page_no"], slot)
                if inspected["image_sha_view"] != gold["image_sha_view"]:
                    raise ValueError("physical_page_image_mismatch")
                if slot in {"DE1", "HU1", "HU2", "EN1"}:
                    # Text alignment also appears in charts. A layout-only
                    # inspection must identify the source as a numeric table.
                    _visual_check(entry, "numeric_table")
                if slot in {"SC1", "EN2", "CH1"}:
                    _visual_check(
                        entry,
                        {"SC1": "raster_text", "EN2": "multi_column", "CH1": "chart"}[
                            slot
                        ],
                    )
            else:
                if gold["page_no"] != 1:
                    raise ValueError("native_control_page")
                from railway_engine.documents.news.html import read_warc

                native = read_warc(
                    data, entry["source_url"], expected_sha=gold["artifact_sha256"]
                )
                if not any(block["text"].strip() for block in native["blocks"]):
                    raise ValueError("native_text_missing")
                inspected = {"native_control": True, "geometry_metrics": "unsupported"}
            entry["source_checks"] = inspected
            entry["fetch_id"] = str(fetch["id"])
            checked.append(entry)
        except (ValueError, KeyError, TypeError, OSError) as exc:
            # Avoid paths, source text or connection details in diagnostics.
            reason = (
                str(exc)
                if type(exc) is ValueError
                and len(str(exc)) < 100
                and " " not in str(exc)
                else type(exc).__name__
            )
            unresolved.append({"slot": slot, "reason": reason})
    present = {p["slot"] for p in checked}
    missing = [slot for slot in SLOTS if slot not in present]
    return {
        "pages": checked,
        "ready_for_assignment": not unresolved and not missing,
        "coverage": {
            "target": 10,
            "selected": len(checked),
            "pdf_targets": sum(not p["slot"].startswith("WEB") for p in checked),
            "native_controls": sum(p["slot"].startswith("WEB") for p in checked),
            "missing_slots": missing,
        },
        "unresolved": unresolved,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["selection"])
    parser.add_argument("--config", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    if not args.config.is_absolute() or not args.out.is_absolute():
        parser.error("absolute config/output paths required")
    import psycopg

    from railway_engine.storage import Storage

    config = load_json(args.config)
    path = Path(config["selection_path"])
    if not path.is_absolute():
        parser.error("absolute selection_path required")
    with psycopg.connect(os.environ["RAIL_DATABASE_URL"]) as connection:
        store = Storage(os.environ["RAIL_RAW_ROOT"], connection)
        result = validate_selection(
            load_json(path), connection=connection, storage=store
        )
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return 0 if result["ready_for_assignment"] else 3


if __name__ == "__main__":
    raise SystemExit(main())
