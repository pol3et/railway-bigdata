from copy import deepcopy
from uuid import uuid4

import pytest

from labelling.build_pages import canonical_hash
from labelling.tests.conftest import make_bundle, reseal


def returned():
    bundle = make_bundle("pages", 1)
    bundle["assignee"] = str(uuid4())
    bundle["mode"] = "blind"
    bundle["items"][0].pop("prelabel")
    bundle = reseal(bundle)
    item = bundle["items"][0]
    gold = deepcopy(item["payload"]["data"])
    gold["cells"] = [
        dict(
            table_id="t",
            r=1,
            c=1,
            bbox_norm=[0.1, 0.1, 0.3, 0.2],
            text="12",
            value_num="12",
            unit="EUR",
        )
    ]
    gold.update(
        human_confirmed=True,
        confirmed_by=bundle["assignee"],
        confirmed_at="2026-11-16T00:00:00Z",
    )
    for cell in gold["cells"]:
        cell.update(
            row_header=["Rail"], col_header=["2025 EUR"], year=2025, year_required=True
        )
    row = dict(
        item_id=item["item_id"],
        revision=1,
        label="confirmed",
        unsure_reason=None,
        related_kind=None,
        note=None,
        evidence_opened=[],
        time_spent_ms=100,
        blind=True,
        confirmation="correct",
        human_confirmed=True,
        annotation_sha256=canonical_hash(gold),
    )
    ret = dict(
        schema_version="railway-label-return-v1",
        bundle_sha256=bundle["bundle_sha256"],
        labeller=bundle["assignee"],
        exported_utc="2026-11-16T00:00:00Z",
        sessions=[
            dict(kind="pages", input_sha256=bundle["bundle_sha256"], labels=[row])
        ],
        conflicts=[],
    )
    return bundle, ret, {item["item_id"]: gold}


def test_confirmed_round_trip_and_duplicate():
    from railway_engine.evaluation.documents.labels import intake

    bundle, ret, pages = returned()
    result = intake(bundle, ret, pages)
    assert len(result["confirmed_pages"]) == 1
    assert intake(bundle, ret, pages, existing=result) == result
    assert result["exposures"][0]["kind"] == "human_blind_return"


@pytest.mark.parametrize(
    "mutation",
    [
        "annotation",
        "identity",
        "image",
        "revision",
        "assignee",
        "hash",
        "blind",
        "family",
        "confirmation",
    ],
)
def test_stale_leaked_or_unconfirmed_truth_rejected(mutation):
    from railway_engine.evaluation.documents.labels import intake

    bundle, ret, pages = returned()
    row = ret["sessions"][0]["labels"][0]
    gold = next(iter(pages.values()))
    if mutation == "annotation":
        gold["cells"][0]["value_num"] = "999"
    if mutation == "identity":
        gold["page_no"] += 1
        row["annotation_sha256"] = canonical_hash(gold)
    if mutation == "image":
        gold["image_sha_view"] = "f" * 64
        row["annotation_sha256"] = canonical_hash(gold)
    if mutation == "revision":
        gold["revision"] += 1
        row["annotation_sha256"] = canonical_hash(gold)
    if mutation == "assignee":
        ret["labeller"] = str(uuid4())
    if mutation == "hash":
        ret["bundle_sha256"] = "f" * 64
    if mutation == "blind":
        row["blind"] = False
    if mutation == "family":
        bundle["items"][0]["prelabel"] = make_bundle("pages", 1)["items"][0]["prelabel"]
        bundle = reseal(bundle)
        ret["bundle_sha256"] = bundle["bundle_sha256"]
        ret["sessions"][0]["input_sha256"] = bundle["bundle_sha256"]
    if mutation == "confirmation":
        gold["human_confirmed"] = False
        row["annotation_sha256"] = canonical_hash(gold)
    with pytest.raises(ValueError):
        intake(bundle, ret, pages)


def test_unsure_partial_and_missing_payload():
    from railway_engine.evaluation.documents.labels import intake

    bundle, ret, pages = returned()
    with pytest.raises(ValueError):
        intake(bundle, ret, {})
    ret["sessions"][0]["labels"][0].update(
        label="unsure", confirmation="unsure", unsure_reason="unreadable"
    )
    result = intake(bundle, ret, pages)
    assert result["confirmed_pages"] == [] and result["labelled"] == 0


def test_association_schema_and_oversized_gold():
    from railway_engine.documents.parse.contracts import validate

    _, _, pages = returned()
    gold = next(iter(pages.values()))
    validate("page-gold", gold)
    gold["cells"] *= 10001
    with pytest.raises(ValueError):
        validate("page-gold", gold)


# LA's actual offline browser, with a corrected payload and return downloaded separately.
from labelling.tests.conftest import (
    browser,
    built,
    context,
    export_payload,
    export_return,
    page,
)


def test_offline_page_return_hashes_saved_annotation(page, built, tmp_path):
    import json

    from playwright.sync_api import expect

    from railway_engine.evaluation.documents.labels import intake

    issued, ret, pages = returned()
    target = built(issued, mode="pages", blind=True, reviewer_id=issued["assignee"])
    page.goto(target.as_uri())
    expect(page.locator("#count")).to_contain_text("0 / 1")
    page.keyboard.press("m")
    gold = next(iter(pages.values()))
    page.locator("#annotation").fill(json.dumps(gold))
    page.locator("#annotation").dispatch_event("change")
    page.get_by_label("Label", exact=True).select_option("confirmed")
    page.keyboard.press("Control+Enter")
    expect(page.locator("#count")).to_contain_text("1 / 1")
    actual = export_return(page, tmp_path)
    annotation = export_payload(page, tmp_path)
    assert actual["sessions"][0]["labels"][0]["annotation_sha256"] == canonical_hash(
        annotation
    )
    assert (
        intake(issued, actual, {issued["items"][0]["item_id"]: annotation})["labelled"]
        == 1
    )


def test_offline_regions_have_kind_and_order_controls(page, built):
    from playwright.sync_api import expect

    issued, _, _ = returned()
    page.goto(
        built(issued, mode="pages", blind=True, reviewer_id=issued["assignee"]).as_uri()
    )
    expect(page.locator("#count")).to_contain_text("0 / 1")
    page.keyboard.press("m")
    page.get_by_role("button", name="Add region", exact=True).click()
    expect(page.get_by_label("Region block kind", exact=True)).to_be_visible()
    page.get_by_label("Region block kind", exact=True).select_option("paragraph")
    page.get_by_label("Reading order", exact=True).fill("region-1")
    import json

    annotation = json.loads(page.locator("#annotation").input_value())
    assert annotation["reading_order"] == ["region-1"]


def test_page_assignment_reuses_golden_flow_and_exports_one_bound_file(page, tmp_path):
    from playwright.sync_api import expect

    from railway_engine.evaluation.documents.preparation import (
        build_assignment_page,
        unpack_page_export,
    )

    issued, _, pages = returned()
    item = issued["items"][0]
    from labelling.tests.conftest import PNG

    image = tmp_path / "source.png"
    image.write_bytes(PNG)
    selection = {
        "pages": [
            {
                "slot": "DE1",
                "gold": item["payload"]["data"],
                "image_path": str(image),
                "source_url": "https://example.invalid/report.pdf",
                "captured_at": "2026-11-16T00:00:00Z",
                "publisher": "Synthetic publisher",
                "dataset_title": "Synthetic report",
            }
        ]
    }
    requests = []
    page.on(
        "request",
        lambda r: (
            requests.append(r.url) if r.url.startswith(("http:", "https:")) else None
        ),
    )
    path = build_assignment_page(issued, selection, tmp_path / "pages.html")
    page.goto(path.as_uri())
    expect(page.locator(".flow")).to_be_visible()
    expect(page.locator("#question-lang")).to_contain_text(
        item["payload"]["data"]["language"].upper()
    )
    expect(page.locator("#summary")).to_contain_text("English")
    expect(page.locator("#evidence-list")).to_contain_text("Synthetic publisher")
    expect(page.get_by_role("link", name="Original source ↗")).to_have_attribute(
        "href", "https://example.invalid/report.pdf"
    )
    expect(page.get_by_role("radiogroup", name="Page decision")).to_be_visible()
    annotation = next(iter(pages.values()))
    annotation["regions"] = [
        {
            "id": "r1",
            "kind": "text",
            "bbox_norm": [0, 0, 1, 1],
            "text": "Synthetic source words",
        }
    ]
    annotation["reading_order"] = ["r1"]
    page.get_by_text("Edit the full page annotation (optional)").click()
    page.get_by_label("Page annotation JSON").fill(__import__("json").dumps(annotation))
    page.get_by_label("Page annotation JSON").dispatch_event("input")
    page.get_by_role("button", name="Save this page", exact=True).click()
    expect(page.locator("#case-status")).to_have_text("Saved")
    expect(page.locator("#recorded")).to_contain_text("What will be recorded:")
    with page.expect_download() as download:
        page.get_by_role("button", name="Download my labels (JSON)").click()
    output = tmp_path / "page-labels.json"
    download.value.save_as(output)
    accepted = unpack_page_export(issued, __import__("json").loads(output.read_text()))
    assert accepted["labelled"] == 1
    assert requests == []


def open_assignment(page, tmp_path, slot="DE1"):
    """Build the real assignment page for one synthetic blind slot and open it."""
    from labelling.tests.conftest import PNG
    from railway_engine.evaluation.documents.preparation import build_assignment_page

    issued, _, _ = returned()
    item = issued["items"][0]
    image = tmp_path / "source.png"
    image.write_bytes(PNG)
    selection = {
        "pages": [
            {
                "slot": slot,
                "gold": item["payload"]["data"],
                "image_path": str(image),
                "source_url": "https://example.invalid/report.pdf",
                "captured_at": "2026-11-16T00:00:00Z",
                "publisher": "Synthetic publisher",
                "dataset_title": "Synthetic report",
            }
        ]
    }
    errors = []
    page.on("pageerror", lambda e: errors.append(str(e)))
    path = build_assignment_page(issued, selection, tmp_path / "pages.html")
    page.goto(path.as_uri())
    return issued, errors


def draw(page, start, end):
    """Drag a rectangle over the source image, in fractions of its size."""
    image = page.locator("#evidence-list img")
    image.scroll_into_view_if_needed()
    box = image.bounding_box()
    page.mouse.move(
        box["x"] + box["width"] * start[0], box["y"] + box["height"] * start[1]
    )
    page.mouse.down()
    page.mouse.move(box["x"] + box["width"] * end[0], box["y"] + box["height"] * end[1])
    page.mouse.up()


def stored_page(page, issued):
    state = page.evaluate(
        "key => JSON.parse(localStorage.getItem(key))",
        f"railway-page-gold:{issued['bundle_sha256']}",
    )
    return state["drafts"][issued["items"][0]["item_id"]]["page"], state


def test_removing_a_drawn_region_updates_every_view(page, tmp_path):
    from playwright.sync_api import expect

    issued, errors = open_assignment(page, tmp_path)
    marks = page.locator("ol[aria-label='Selected source regions'] li")
    overlays = page.locator("[aria-label^='Highlighted region']")
    draw(page, (0.1, 0.1), (0.5, 0.3))
    expect(marks).to_have_count(1)
    expect(overlays).to_have_count(1)
    expect(page.get_by_label("Reading order")).to_have_value("region-1")
    page.get_by_label("Words in region-1").fill("Tabelle 2")
    expect(marks.first).to_contain_text("Tabelle 2")
    page.get_by_role("button", name="Add table cell").click()
    page.get_by_label("Cell 1 box from region").select_option("region-1")
    expect(page.get_by_label("Cell 1 box (x0, y0, x1, y1)")).not_to_have_value(
        "0,0,1,1"
    )
    expect(page.locator("#recorded")).to_contain_text("1 source region")

    page.get_by_role("button", name="Remove region-1").click()

    expect(marks).to_have_count(0)
    expect(overlays).to_have_count(0)
    expect(page.get_by_label("Reading order")).to_have_value("")
    expect(page.get_by_label("Cell 1 box from region")).to_have_value("")
    expect(page.get_by_label("Cell 1 box (x0, y0, x1, y1)")).to_have_value("0,0,1,1")
    expect(page.locator("#recorded")).to_contain_text("0 source regions")
    expect(page.locator("#missing")).to_contain_text("Cell 1: draw or pick its box")
    stored, _ = stored_page(page, issued)
    assert stored["regions"] == [] and stored["reading_order"] == []
    assert stored["cells"][0]["bbox_norm"] == [0, 0, 1, 1]

    page.get_by_role("button", name="Undo last removal").click()
    expect(marks).to_have_count(1)
    expect(overlays).to_have_count(1)
    expect(page.get_by_label("Reading order")).to_have_value("region-1")
    expect(page.get_by_label("Cell 1 box from region")).to_have_value("region-1")
    stored, _ = stored_page(page, issued)
    assert [r["id"] for r in stored["regions"]] == ["region-1"]
    assert stored["cells"][0]["bbox_norm"] == stored["regions"][0]["bbox_norm"]

    page.get_by_role("button", name="Remove cell 1").click()
    expect(page.get_by_label("Cell 1 box from region")).to_have_count(0)
    expect(page.locator("#recorded")).to_contain_text("0 cells")
    page.get_by_role("button", name="Undo last removal").click()
    expect(page.get_by_label("Cell 1 box from region")).to_have_value("region-1")
    assert errors == []


def test_cell_box_can_be_drawn_without_adding_a_region(page, tmp_path):
    from playwright.sync_api import expect

    issued, errors = open_assignment(page, tmp_path)
    page.get_by_role("button", name="Add table cell").click()
    page.get_by_role("button", name="Draw cell 1’s box on the page").click()
    draw(page, (0.2, 0.2), (0.4, 0.3))
    expect(page.locator("[aria-label^='Highlighted region']")).to_have_count(0)
    expect(page.locator("[aria-label='Box of cell 1']")).to_have_count(1)
    expect(page.get_by_label("Cell 1 box (x0, y0, x1, y1)")).not_to_have_value(
        "0,0,1,1"
    )
    expect(page.locator("#missing")).not_to_contain_text("Cell 1: draw or pick its box")
    stored, _ = stored_page(page, issued)
    assert stored["regions"] == [] and stored["reading_order"] == []
    assert stored["cells"][0]["bbox_norm"] != [0, 0, 1, 1]
    assert errors == []


def test_saved_page_edits_must_be_saved_again_before_download(page, tmp_path):
    from playwright.sync_api import expect

    open_assignment(page, tmp_path)
    draw(page, (0.1, 0.1), (0.5, 0.3))
    page.get_by_label("Words in region-1").fill("Synthetic words")
    page.get_by_role("button", name="Save this page", exact=True).click()
    expect(page.locator("#case-status")).to_have_text("Saved")
    draw(page, (0.1, 0.5), (0.5, 0.7))
    page.get_by_role("button", name="Remove region-1").click()
    expect(page.locator("#case-status")).to_contain_text("changed since you saved")
    page.get_by_role("button", name="Download my labels (JSON)").click()
    expect(page.locator("#error")).to_contain_text("DE1")


def test_purpose_block_and_page_question_are_plain(page, tmp_path):
    from playwright.sync_api import expect

    _, errors = open_assignment(page, tmp_path)
    purpose = page.locator("#purpose")
    expect(purpose).to_be_visible()
    for text in (
        "What this is for",
        "answer key",
        "two document readers",
        "Why you work blind",
        "What to do on each page",
        "How long it takes",
        "What to send back",
        "page-labels.json",
    ):
        expect(purpose).to_contain_text(text)
    expect(page.locator(".flow")).to_contain_text("Source page")
    expect(page.locator(".flow")).to_contain_text("Readers scored against it")
    expect(page.locator(".flow")).not_to_contain_text("Question")
    expect(page.locator("#question")).not_to_contain_text("reading order?")
    expect(page.locator("#question-lang")).to_have_text("English (EN)")
    expect(page.locator("#missing")).to_contain_text("Draw a box")
    expect(page.locator("#case-list")).to_contain_text("not started")
    assert errors == []


def test_browser_labelled_page_is_accepted_by_intake(page, tmp_path):
    import json

    from playwright.sync_api import expect

    from railway_engine.evaluation.documents.preparation import unpack_page_export

    issued, errors = open_assignment(page, tmp_path)
    draw(page, (0.1, 0.1), (0.6, 0.3))
    draw(page, (0.1, 0.5), (0.6, 0.8))
    page.get_by_role("button", name="Remove region-1").click()
    page.get_by_label("Words in region-2").fill("Forderung Auftragnehmer 168,83")
    page.get_by_label("Kind of block for region-2").select_option("table")
    page.get_by_role("button", name="Add table cell").click()
    page.get_by_label("Cell 1 box from region").select_option("region-2")
    page.get_by_label("Cell 1 words as printed").fill("168,83")
    page.get_by_label("Cell 1 number").fill("168.83")
    page.get_by_label("Cell 1 unit").fill("Mio. EUR")
    page.get_by_label("Cell 1 year").fill("2015")
    page.get_by_label("Cell 1 row headers").fill("Forderung Auftragnehmer")
    page.get_by_label("Cell 1 column headers").fill("Betrag | in Mio. EUR")
    page.get_by_role("button", name="Save this page", exact=True).click()
    expect(page.locator("#case-status")).to_have_text("Saved")
    with page.expect_download() as download:
        page.get_by_role("button", name="Download my labels (JSON)").click()
    output = tmp_path / "page-labels.json"
    download.value.save_as(output)
    exported = json.loads(output.read_text())
    accepted = unpack_page_export(issued, exported)
    assert accepted["labelled"] == 1
    gold = accepted["confirmed_pages"][0]
    assert [r["id"] for r in gold["regions"]] == ["region-2"]
    assert gold["reading_order"] == ["region-2"]
    assert gold["cells"][0]["bbox_norm"] == gold["regions"][0]["bbox_norm"]
    assert gold["cells"][0]["value_num"] == "168.83"
    assert errors == []
