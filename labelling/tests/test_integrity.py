"""Boundary checks: corrupt files and draft/resume data must not erase work."""

import copy
import json
import subprocess
import sys
from pathlib import Path

import pytest
from playwright.sync_api import expect

from conftest import export_return, reseal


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


def test_blind_nested_reader_metadata_is_removed(page, built, bundle):
    bundle["items"][0]["payload"]["metadata"] = {"reader_id": "LEAK-reader", "system_name": "LEAK-system", "model_family": "LEAK-family", "proposal": {"label": "LEAK-proposal"}}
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
    bundle["items"] = [bundle["items"][0]]
    item = bundle["items"][0]
    item["kind"] = "parse.page_gold"
    item["payload"]["image_data"] = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jWZkAAAAASUVORK5CYII="
    item["proposal"] = {"label": "confirmed", "annotation": {"cells": []}}
    page.goto(built(reseal(bundle), mode="pages").as_uri())
    page.keyboard.press("m")
    page.get_by_role("button", name="Add cell", exact=True).click()
    page.get_by_label("Printed value").fill("0")
    rectangle = page.locator(".page-canvas").bounding_box()
    page.mouse.move(rectangle["x"] + rectangle["width"] * 0.1, rectangle["y"] + rectangle["height"] * 0.2)
    page.mouse.down()
    page.mouse.move(rectangle["x"] + rectangle["width"] * 0.7, rectangle["y"] + rectangle["height"] * 0.8)
    page.mouse.up()
    page.keyboard.press("Control+Enter")
    cell = export_return(page, tmp_path)["sessions"][0]["labels"][0]["annotation"]["cells"][0]
    assert cell["box"] == pytest.approx([0.1, 0.2, 0.7, 0.8], abs=0.005)
    page.get_by_role("button", name="Needs change [M]").click()
    page.get_by_label("Left", exact=True).fill("1.2")
    page.keyboard.press("Control+Enter")
    expect(page.get_by_role("alert")).to_contain_text("box")
    assert export_return(page, tmp_path)["sessions"][0]["labels"][0]["revision"] == 1


def test_command_builds_disk_pages(tmp_path):
    result = subprocess.run([sys.executable, "-m", "labelling", "build-pages", "--out", str(tmp_path)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert sorted(path.name for path in tmp_path.glob("*.html")) == ["synthetic-answers.html", "synthetic-cases.html", "synthetic-pages.html", "synthetic-pairs.html"]


def test_wrong_hash_never_writes_output(bundle, tmp_path):
    from labelling.build_pages import build_page

    bundle["sha256"] = "0" * 64
    target = tmp_path / "bad.html"
    with pytest.raises(ValueError, match="hash"):
        build_page(bundle, target, mode="pairs")
    assert not target.exists()
