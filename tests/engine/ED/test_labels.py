from copy import deepcopy
from uuid import uuid4
import pytest
from labelling.tests.conftest import make_bundle, reseal
from labelling.build_pages import canonical_hash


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
    context,
    page,
    built,
    export_return,
    export_payload,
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
    expect(page.locator("#summary")).to_contain_text(
        item["payload"]["data"]["language"].upper()
    )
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
