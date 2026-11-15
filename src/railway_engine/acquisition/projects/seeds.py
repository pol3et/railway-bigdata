"""Ten bounded capture requests and acceptance predicates, never document parsing."""

import io
from pathlib import Path

import yaml


def load(path):
    data = yaml.safe_load(Path(path).read_text())
    docs = data["documents"]
    if len({x["id"] for x in docs}) != len(docs):
        raise ValueError("Duplicate seed identity")
    for item in docs:
        if not item.get("url", "").startswith("https://"):
            raise ValueError("Seed URL required")
    return docs


def item_ref(item):
    return {
        "item_key": item["id"],
        "url": item["url"],
        "method": "GET",
        "params": {},
        "upstream_version": None,
        "expected_media": item["expected_media"],
        "size_hint": None,
        "member_of": None,
    }


def inspect_pdf(data):
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    text_pages = 0
    image_pages = 0
    scan_resolution_pages = 0
    for page in reader.pages:
        text_pages += bool((page.extract_text() or "").strip())
        image_pages += bool(page.images)
        # A tiny logo or one-pixel placeholder is not a readable page scan.
        resources = page.get("/Resources", {})
        objects = resources.get("/XObject", {}) if resources else {}
        raster = [x.get_object() for x in objects.values()]
        scan_resolution_pages += any(
            x.get("/Subtype") == "/Image"
            and min(x.get("/Width", 0), x.get("/Height", 0)) >= 600
            for x in raster
        )
    pages = len(reader.pages)
    return {
        "pages": pages,
        "text_pages": text_pages,
        "image_pages": image_pages,
        "scan_resolution_pages": scan_resolution_pages,
        "scan_accepted": pages > 0
        and text_pages * 2 < pages
        and scan_resolution_pages * 2 > pages,
    }
