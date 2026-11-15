import copy
import json

import pytest
from playwright.sync_api import expect

from conftest import export_return, reseal


def test_offline_opens_without_network(page, built, bundle):
    requests, errors = [], []
    page.on("request", lambda request: requests.append(request.url))
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.goto(built(bundle).as_uri())
    expect(page.get_by_role("heading", name="Synthetic pair 1: same project?")).to_be_visible()
    expect(page.get_by_role("button", name="Correct [C]")).to_be_visible()
    assert all(url.startswith(("file:", "data:", "blob:")) for url in requests)
    assert errors == []


def test_keyboard_correct_or_edit(page, built, bundle, tmp_path):
    page.goto(built(bundle).as_uri())
    page.keyboard.press("c")
    expect(page.get_by_role("heading", name="Synthetic pair 2: same project?")).to_be_visible()
    page.keyboard.press("m")
    expect(page.get_by_label("Label", exact=True)).to_be_focused()
    page.get_by_label("Label", exact=True).select_option("no")
    page.keyboard.press("Control+Enter")
    labels = export_return(page, tmp_path)["sessions"][0]["labels"]
    assert [(row["item_id"], row["label"]) for row in labels] == [("PAIR-1", "yes"), ("PAIR-2", "no")]
    assert all(row["revision"] == 1 and row["time_spent_ms"] >= 0 for row in labels)


def test_shortcuts_ignore_text_fields(page, built, bundle, tmp_path):
    page.goto(built(bundle).as_uri())
    page.keyboard.press("m")
    note = page.get_by_label("Note", exact=True)
    note.fill("Typing c m j k x 1 2 3 must stay text.")
    note.press("c")
    expect(page.get_by_role("heading", name="Synthetic pair 1: same project?")).to_be_visible()
    assert export_return(page, tmp_path)["sessions"][0]["labels"] == []


def test_downloaded_resume_preserves_labels(context, built, bundle, tmp_path):
    page = context.new_page()
    page.goto(built(bundle).as_uri())
    page.keyboard.press("c")
    page.keyboard.press("m")
    page.get_by_label("Note", exact=True).fill("Unfinished draft")
    before = export_return(page, tmp_path)
    with page.expect_download() as downloaded:
        page.get_by_role("button", name="Save resume page").click()
    resume = tmp_path / "resume.html"
    downloaded.value.save_as(resume)
    other = context.browser.new_context(accept_downloads=True)
    reopened = other.new_page()
    reopened.goto(resume.as_uri())
    assert export_return(reopened, tmp_path)["sessions"] == before["sessions"]
    expect(reopened.get_by_label("Note", exact=True)).to_have_value("Unfinished draft")
    other.close()


def test_export_reimport_is_lossless(page, built, bundle, tmp_path):
    page.goto(built(bundle).as_uri())
    page.keyboard.press("c")
    first = export_return(page, tmp_path)
    path = tmp_path / "first.json"
    path.write_text(json.dumps(first))
    page.get_by_label("Import return JSON").set_input_files(path)
    assert export_return(page, tmp_path)["sessions"] == first["sessions"]
    page.get_by_label("Import return JSON").set_input_files(path)
    assert export_return(page, tmp_path)["sessions"] == first["sessions"]


def test_storage_denied_still_resumable(context, built, bundle, tmp_path):
    context.add_init_script("Object.defineProperty(window, 'localStorage', {get() {throw new DOMException('Denied', 'SecurityError')}})")
    page = context.new_page()
    page.goto(built(bundle).as_uri())
    page.keyboard.press("c")
    expect(page.get_by_role("status")).to_contain_text("resume")
    with page.expect_download() as downloaded:
        page.keyboard.press("Control+s")
    resume = tmp_path / "denied.html"
    downloaded.value.save_as(resume)
    page.goto(resume.as_uri())
    assert export_return(page, tmp_path)["sessions"][0]["labels"][0]["label"] == "yes"


def test_bundle_hash_mismatch_rejected(page, built, bundle, tmp_path):
    from labelling.build_pages import build_page

    changed = copy.deepcopy(bundle)
    changed["items"][0]["payload"]["question"] = "Tampered"
    with pytest.raises(ValueError, match="hash"):
        build_page(changed, tmp_path / "bad.html", mode="pairs")
    page.goto(built(bundle).as_uri())
    page.keyboard.press("c")
    first = export_return(page, tmp_path)
    first["bundle_sha256"] = "0" * 64
    path = tmp_path / "foreign.json"
    path.write_text(json.dumps(first))
    page.get_by_label("Import return JSON").set_input_files(path)
    expect(page.get_by_role("alert")).to_contain_text("hash")
    assert export_return(page, tmp_path)["sessions"][0]["labels"][0]["revision"] == 1


def test_injection_text_is_inert(page, built, bundle):
    attack = '</script><script>window.ATTACKED=true</script><img src="https://invalid.example/x" onerror="window.ATTACKED=true">'
    bundle["items"][0]["payload"]["question"] = attack
    bundle["items"][0]["payload"]["evidence"][0]["text"] = attack
    page.goto(built(reseal(bundle)).as_uri())
    expect(page.get_by_role("heading", name=attack, exact=True)).to_be_visible()
    assert page.evaluate("window.ATTACKED === undefined")
    assert page.locator('img[src^="https:"]').count() == 0


def test_blind_bundle_has_no_proposal(page, built, bundle):
    target = built(bundle, blind=True)
    text = target.read_text()
    payload = json.loads(text.split('<script id="bundle-data" type="application/json">')[1].split('</script>')[0])
    assert "proposal" not in json.dumps(payload)
    assert "synthetic-proposer-family" not in text
    page.goto(target.as_uri())
    expect(page.get_by_role("button", name="Correct [C]")).to_have_count(0)
    page.keyboard.press("1")
    page.keyboard.press("Control+Enter")
    expect(page.get_by_role("heading", name="Synthetic pair 2: same project?")).to_be_visible()


def test_page_cells_can_be_corrected_and_boxed(page, built, bundle, tmp_path):
    payload = {
        "question": "Synthetic page", "page_no": 1,
        "image_data": "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jWZkAAAAASUVORK5CYII=",
    }
    bundle["items"] = [bundle["items"][0]]
    bundle["items"][0].update(kind="parse.page_gold", payload=payload, proposal={"label": "confirmed", "annotation": {"cells": []}})
    page.goto(built(reseal(bundle), mode="pages").as_uri())
    page.keyboard.press("m")
    page.get_by_role("button", name="Add cell").click()
    page.get_by_label("Printed value").fill("1 234,50")
    page.get_by_label("Unit", exact=True).fill("EUR")
    for name, value in [("Left", "0.1"), ("Top", "0.2"), ("Right", "0.7"), ("Bottom", "0.4")]:
        page.get_by_label(name, exact=True).fill(value)
    page.keyboard.press("Control+Enter")
    row = export_return(page, tmp_path)["sessions"][0]["labels"][0]
    assert row["annotation"]["cells"][0]["value_printed"] == "1 234,50"
    assert row["annotation"]["cells"][0]["box"] == [0.1, 0.2, 0.7, 0.4]
    assert row["annotation"]["cells"][0]["unit"] == "EUR"


@pytest.mark.parametrize("mode", ["cases", "answers", "pairs", "pages"])
def test_compiler_builds_all_modes(page, built, bundle, mode):
    page.goto(built(bundle, mode=mode).as_uri())
    expect(page.get_by_role("heading", name="Synthetic pair 1: same project?")).to_be_visible()
    expect(page.get_by_role("button", name="Save and next")).to_be_visible()
