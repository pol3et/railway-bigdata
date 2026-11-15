"""Boundary checks: corrupt files and draft/resume data must not erase work."""

import copy
import base64
import json
import struct
import subprocess
import sys
import zlib
from pathlib import Path

import pytest
from playwright.sync_api import expect

from labelling.tests.conftest import export_return, export_payload, make_bundle, reseal


@pytest.mark.parametrize("mutation", ["assignment", "foreign_item", "label", "revision", "blind", "annotation", "same_revision_changed", "unknown_field", "unsure_without_reason"])
def test_invalid_return_is_atomic(page, built, bundle, tmp_path, mutation):
    page.goto(built(bundle).as_uri())
    page.keyboard.press("c")
    value = export_return(page, tmp_path)
    before = copy.deepcopy(value["sessions"])
    row = value["sessions"][0]["labels"][0]
    if mutation == "assignment": value["labeller"] = "somebody-else"
    if mutation == "foreign_item": row["item_id"] = "NOT-ISSUED"
    if mutation == "label": row["label"] = "invented"
    if mutation == "revision": row["revision"] = 0
    if mutation == "blind": row["blind"] = True
    if mutation == "annotation": row["annotation"] = []
    if mutation == "same_revision_changed": row["note"] = "Changed without a revision"
    if mutation == "unknown_field": row.update(unexpected="bad", revision=2)
    if mutation == "unsure_without_reason": row.update(label="unsure", revision=2, unsure_reason=None)
    path = tmp_path / "invalid.json"
    path.write_text(json.dumps(value))
    page.get_by_label("Import return JSON").set_input_files(path)
    expect(page.get_by_role("alert")).to_be_visible()
    assert export_return(page, tmp_path)["sessions"] == before


def test_corrupt_embedded_bundle_is_rejected(page, built, bundle):
    path = built(bundle)
    path.write_text(path.read_text().replace("Synthetic pair 1", "Changed pair 1"))
    page.goto(path.as_uri())
    expect(page.get_by_role("alert")).to_contain_text("hash")
    expect(page.get_by_role("button", name="Export JSON", exact=True)).to_be_disabled()


def test_blind_prelabel_metadata_is_removed(page, built, bundle):
    bundle["items"][0]["prelabel"]["model_family"] = "LEAK-family"
    path = built(reseal(bundle), blind=True)
    assert "LEAK-" not in path.read_text()


def test_contenteditable_shortcuts_are_ignored(page, built, bundle):
    page.goto(built(bundle).as_uri())
    page.evaluate("document.querySelector('#note').insertAdjacentHTML('afterend', '<div contenteditable aria-label=Scratch>draft</div>')")
    scratch = page.locator("[contenteditable]")
    scratch.focus()
    page.keyboard.press("c")
    expect(page.get_by_role("heading", name="Synthetic pair 1: same project?")).to_be_visible()


def test_import_preserves_unsaved_other_item_drafts(page, built, bundle, tmp_path):
    page.goto(built(bundle).as_uri())
    page.keyboard.press("c")
    value = export_return(page, tmp_path)
    page.keyboard.press("m")
    page.get_by_label("Note", exact=True).fill("Do not discard this draft")
    path = tmp_path / "return.json"
    path.write_text(json.dumps(value))
    page.get_by_label("Import return JSON").set_input_files(path)
    expect(page.get_by_label("Note", exact=True)).to_have_value("Do not discard this draft")


def test_page_box_drag_and_invalid_geometry(page, built, bundle, tmp_path):
    bundle = make_bundle("pages", count=1)
    page.goto(built(bundle, mode="pages").as_uri())
    page.keyboard.press("m")
    page.get_by_role("button", name="Add cell", exact=True).click()
    page.get_by_label("Printed value").fill("0")
    rectangle = page.locator(".page-canvas").bounding_box()
    page.mouse.move(rectangle["x"] + rectangle["width"] * 0.1, rectangle["y"] + rectangle["height"] * 0.2)
    page.mouse.down()
    page.mouse.move(rectangle["x"] + rectangle["width"] * 0.7, rectangle["y"] + rectangle["height"] * 0.8)
    page.mouse.up()
    page.keyboard.press("Control+Enter")
    cell = export_payload(page, tmp_path)["cells"][0]
    assert cell["bbox_norm"] == pytest.approx([0.1, 0.2, 0.7, 0.8], abs=0.005)
    page.get_by_role("button", name="Needs change [M]").click()
    page.get_by_label("Left", exact=True).fill("1.2")
    page.keyboard.press("Control+Enter")
    expect(page.get_by_role("alert")).to_contain_text("box")
    assert export_return(page, tmp_path)["sessions"][0]["labels"][0]["revision"] == 1


def test_command_builds_disk_pages(tmp_path):
    result = subprocess.run([sys.executable, "-m", "labelling", "build-pages", "--out", str(tmp_path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in tmp_path.glob("*.html")) == ["synthetic-answers.html", "synthetic-cases.html", "synthetic-pages.html", "synthetic-pairs.html"]


def test_generated_practice_page_has_valid_png(tmp_path):
    result = subprocess.run([sys.executable, '-m', 'labelling', 'build-pages', '--mode', 'pages', '--out', str(tmp_path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    html = (tmp_path / 'synthetic-pages.html').read_text()
    wire = json.loads(html.split('<script id="bundle-data" type="application/json">')[1].split('</script>')[0])
    for image in wire['images'].values():
        raw = base64.b64decode(image.split(',')[1])
        offset = 8
        while offset < len(raw):
            size = struct.unpack('>I', raw[offset:offset + 4])[0]
            chunk = raw[offset + 4:offset + 8 + size]
            crc = struct.unpack('>I', raw[offset + 8 + size:offset + 12 + size])[0]
            assert crc == zlib.crc32(chunk)
            offset += size + 12


def test_wrong_hash_never_writes_output(bundle, tmp_path):
    from labelling.build_pages import build_page

    bundle["bundle_sha256"] = "0" * 64
    target = tmp_path / "bad.html"
    with pytest.raises(ValueError, match="hash"):
        build_page(bundle, target, mode="pairs")
    assert not target.exists()
