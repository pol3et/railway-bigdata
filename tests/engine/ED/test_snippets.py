"""Snippet key: blind seeded sampling, browser flow, intake and scoring.

All images, pages and answers here are synthetic.
"""

from copy import deepcopy
import hashlib
import io
import json
from uuid import uuid4

import numpy as np
from PIL import Image, ImageDraw, ImageFont
import pytest

from labelling.build_pages import canonical_hash
from railway_engine.evaluation.documents import snippets
from railway_engine.evaluation.documents.snippets import (
    check_annotation,
    number_value,
    recommend,
    sample,
    score_snippets,
    unpack_snippet_export,
)

W, H = 1000, 1400


def font(size):
    try:
        return ImageFont.truetype("DejaVuSans.ttf", size)
    except OSError:
        return ImageFont.load_default(size=size)


def synthetic_page():
    """Prose lines, a ruled number table, a filled bar, a noisy photo patch."""
    image = Image.new("L", (W, H), 255)
    d = ImageDraw.Draw(image)
    for i in range(6):
        d.text((80, 100 + i * 34), f"Zeile {i} mit einigen Wörtern über Bahnstrecken und Kosten", fill=0, font=font(20))
    d.line((60, 400, 940, 400), fill=0, width=2)  # table rule
    d.line((300, 380, 300, 700), fill=0, width=2)  # column rule
    for r in range(8):
        d.text((80, 420 + r * 34), f"Reihe {r}", fill=0, font=font(18))
        for c in range(4):
            d.text((340 + c * 150, 420 + r * 34), f"{(r + 1) * 1000 + c * 37:,}".replace(",", " "), fill=0, font=font(18))
    d.rectangle((80, 760, 600, 860), fill=90)  # chart bar, no words
    rng = np.random.default_rng(1)
    noise = rng.integers(0, 255, (200, 300), dtype=np.uint8)
    image.paste(Image.fromarray(noise), (600, 1000))  # photograph-like texture
    return image


@pytest.fixture(scope="module")
def page_image():
    return synthetic_page()


@pytest.fixture(scope="module")
def gray(page_image):
    return np.asarray(page_image, dtype=np.float32)


def inside(box, area):
    return box[0] >= area[0] and box[1] >= area[1] and box[2] <= area[2] and box[3] <= area[3]


def test_sampling_is_seeded_and_lands_on_words_only(gray):
    a = sample(gray, count=12, seed=7)
    assert a == sample(gray, count=12, seed=7)
    assert a != sample(gray, count=12, seed=8)
    assert len(a) == 12
    for box in a:
        assert not inside(box, (78, 758, 602, 862)), "filled bar is not text"
        assert not inside(box, (598, 998, 902, 1202)), "photo texture is not text"
        assert box[3] - box[1] <= snippets.MAX_H
        assert box[2] - box[0] <= snippets.MAX_WIDTH * W + 1


def test_rules_are_removed_and_never_sampled(gray):
    mask = snippets.ink_mask(gray)
    assert not mask[400, 100:900].any()
    leaves = [b for b in snippets.pieces(mask) if snippets.text_like(mask, b, gray)]
    assert all(b[3] - b[1] > 4 for b in leaves)
    # Ruled table rows still split into separate cells.
    assert sum(1 for b in leaves if b[0] >= 330 and 415 <= b[1] <= 700) >= 24


def test_strata_spread_picks_down_the_page(gray):
    boxes = sample(gray, count=6, seed=3)
    centres = sorted((b[1] + b[3]) / 2 for b in boxes)
    assert centres[0] < 300 and centres[-1] > 550


def test_short_share_draws_number_cells_and_band_limits(gray):
    boxes = sample(gray, count=10, seed=5, short_share=0.6)
    assert sum(snippets.short(b) for b in boxes) >= 6
    banded = sample(gray, count=4, seed=5, band=(0.0, 0.25))
    assert banded and all((b[1] + b[3]) / 2 < 0.25 * H for b in banded)


def test_long_lines_are_cut_to_a_few_words(gray):
    for box in sample(gray, count=12, seed=11):
        mask = snippets.ink_mask(gray)
        assert len(snippets.words(mask, box)) <= snippets.MAX_WORDS


@pytest.mark.parametrize(
    "text,language,value",
    [
        ("7 668", "hu", "7668"),
        ("11 238", "hu", "11238"),
        ("168,83", "de", "168.83"),
        ("100,0", "de", "100.0"),
        ("1.204", "de", "1204"),
        ("7.2", "de", "7.2"),
        ("44.6", "en", "44.6"),
        ("1,234.5", "en", "1234.5"),
        ("2,500", "en", "2500"),
        ("2021", "en", "2021"),
        ("−3,5", "de", "-3.5"),
        ("45%", "hu", "45"),
        ("0,5", "hu", "0.5"),
        ("Total", "en", None),
        ("IV.", "hu", None),
        ("2020a)", "hu", None),
        ("13,49 Mio. EUR", "de", None),
    ],
)
def test_number_value(text, language, value):
    assert number_value(text, language) == value


# ---------------------------------------------------------------- issuance


@pytest.fixture
def issued_and_selection(tmp_path, page_image):
    path = tmp_path / "page.png"
    page_image.save(path)
    sha = hashlib.sha256(path.read_bytes()).hexdigest()
    gold = dict(page_id="HU1", artifact_sha256="a" * 64, page_no=8, language="hu", page_kind="table",
                pool="dev", image_sha_view=sha, regions=[], cells=[], reading_order=[],
                human_confirmed=False, confirmed_by=None, confirmed_at=None, revision=1)
    selection = {"pages": [dict(slot="HU1", gold=gold, image_path=str(path), publisher_family="ksh-transport-2022",
                                source_url="https://example.invalid/hu.pdf", captured_at="2026-11-16T00:00:00Z")]}
    plan = {"HU1": dict(count=8, short_share=0.6, labels=True)}
    issued = snippets.issue(selection, str(uuid4()), tmp_path / "out", plan=plan)
    return issued, selection


def test_issued_payload_holds_empty_boxes_only(issued_and_selection, tmp_path):
    issued, _ = issued_and_selection
    page = issued["items"][0]["payload"]["data"]
    assert issued["mode"] == "blind" and len(page["regions"]) == 8
    assert all(r["text"] == "" and r["kind"] == "text" for r in page["regions"])
    assert page["cells"] == [] and page["reading_order"] == [] and not page["human_confirmed"]
    assert json.loads((tmp_path / "out/assignment.json").read_text()) == issued
    leaked = deepcopy(issued)
    leaked["items"][0]["payload"]["data"]["regions"][0]["text"] = "proposed"
    with pytest.raises(ValueError):
        snippets.check_issued(leaked)


def typed_export(issued, answers, unreadable=()):
    """What the browser exports, built in Python for intake tests."""
    item = issued["items"][0]
    data = item["payload"]["data"]
    page = deepcopy(data)
    regions, cells = [], []
    for region in data["regions"]:
        if region["id"] in unreadable:
            continue
        text, row, col = answers.get(region["id"], ("words", "", ""))
        regions.append(dict(region, text=text))
        value = number_value(text, data["language"])
        if value is not None:
            cells.append(dict(table_id=region["id"], r=0, c=0, bbox_norm=region["bbox_norm"], text=text,
                              value_num=value, unit=None, row_header=[row] if row else [],
                              col_header=[col] if col else [], year=None, year_required=False))
    page.update(regions=regions, cells=cells, human_confirmed=True, confirmed_by=issued["assignee"],
                confirmed_at="2026-11-17T10:00:00Z")
    row = dict(item_id=item["item_id"], revision=1, label="confirmed", unsure_reason=None, related_kind=None,
               note=None, evidence_opened=[], time_spent_ms=1000, blind=True, confirmation="correct",
               human_confirmed=True, annotation_sha256=canonical_hash(page))
    labels = dict(schema_version="railway-label-return-v1", bundle_sha256=issued["bundle_sha256"],
                  labeller=issued["assignee"], exported_utc="2026-11-17T10:00:00Z",
                  sessions=[dict(kind="pages", input_sha256=issued["bundle_sha256"], labels=[row])], conflicts=[])
    return dict(schema_version=snippets.EXPORT, labels=labels, pages={item["item_id"]: page},
                unreadable={item["item_id"]: list(unreadable)}, times_ms={item["item_id"]: {}})


def test_typed_return_is_accepted(issued_and_selection):
    issued, _ = issued_and_selection
    first = issued["items"][0]["payload"]["data"]["regions"][0]["id"]
    exported = typed_export(issued, {first: ("1 335", "két- vagy több", "2010")},
                            unreadable=[issued["items"][0]["payload"]["data"]["regions"][1]["id"]])
    result = unpack_snippet_export(issued, exported)
    assert result["labelled"] == 1 and result["sampler"] == snippets.SAMPLER
    cell = result["confirmed_pages"][0]["cells"][0]
    assert cell["value_num"] == "1335" and cell["row_header"] == ["két- vagy több"]


@pytest.mark.parametrize("mutation", ["box", "missing", "order", "unreadable_twice", "hash", "value", "envelope"])
def test_changed_returns_are_refused(issued_and_selection, mutation):
    issued, _ = issued_and_selection
    regions = issued["items"][0]["payload"]["data"]["regions"]
    exported = typed_export(issued, {regions[0]["id"]: ("2 003", "", "")})
    item_id = issued["items"][0]["item_id"]
    page = exported["pages"][item_id]
    if mutation == "box":
        page["regions"][0]["bbox_norm"] = [0, 0, 1, 1]
    elif mutation == "missing":
        page["regions"].pop()
    elif mutation == "order":
        page["reading_order"] = [regions[0]["id"]]
    elif mutation == "unreadable_twice":
        exported["unreadable"][item_id] = [regions[0]["id"]]
    elif mutation == "hash":
        page["regions"][1]["text"] = "changed after export"
    elif mutation == "value":
        page["cells"][0]["value_num"] = "2004"
    else:
        exported["extra"] = True
    with pytest.raises(ValueError):
        unpack_snippet_export(issued, exported)


def export_v2(issued, metrics, unit="million EUR"):
    """A /2 export: the /1 envelope plus ``metrics``; units also sit in the cells."""
    regions = issued["items"][0]["payload"]["data"]["regions"]
    exported = typed_export(issued, {regions[0]["id"]: ("1 335", "Reihe 0", "2010")})
    item_id = issued["items"][0]["item_id"]
    for cell in exported["pages"][item_id]["cells"]:
        cell["unit"] = unit
    # annotation hash covers the page, so recompute it
    row = exported["labels"]["sessions"][0]["labels"][0]
    row["annotation_sha256"] = canonical_hash(exported["pages"][item_id])
    exported.update(schema_version=snippets.EXPORT_2, metrics=metrics)
    return exported, item_id, regions


def test_v2_export_with_metrics_is_accepted_and_v1_still_is(issued_and_selection):
    issued, _ = issued_and_selection
    first = issued["items"][0]["payload"]["data"]["regions"][0]["id"]
    exported, item_id, regions = export_v2(issued, {})
    exported["metrics"] = {item_id: {regions[0]["id"]: dict(metric="track length", unit="km")}}
    result = unpack_snippet_export(issued, exported)
    assert result["metrics"] == exported["metrics"] and result["labelled"] == 1
    assert result["confirmed_pages"][0]["cells"][0]["unit"] == "million EUR"
    v1 = typed_export(issued, {first: ("1 335", "Reihe 0", "2010")})
    assert "metrics" not in unpack_snippet_export(issued, v1)
    with pytest.raises(ValueError):  # /1 must not carry the new key
        unpack_snippet_export(issued, dict(v1, metrics={}))


@pytest.mark.parametrize("bad", ["unknown_item", "unknown_box", "word_box", "empty_metric", "long_metric", "no_metrics_key"])
def test_v2_export_refuses_bad_metrics(issued_and_selection, bad):
    issued, _ = issued_and_selection
    exported, item_id, regions = export_v2(issued, {})
    good = {regions[0]["id"]: dict(metric="track length", unit="km")}
    exported["metrics"] = {item_id: good}
    if bad == "unknown_item":
        exported["metrics"] = {str(uuid4()): good}
    elif bad == "unknown_box":
        exported["metrics"] = {item_id: {"nope-s99": dict(metric="x", unit="")}}
    elif bad == "word_box":  # the second box is typed as a word, not a number
        exported["metrics"] = {item_id: {regions[1]["id"]: dict(metric="x", unit="")}}
    elif bad == "empty_metric":
        good[regions[0]["id"]]["metric"] = "  "
    elif bad == "long_metric":
        good[regions[0]["id"]]["metric"] = "m" * 200
    else:
        del exported["metrics"]
    with pytest.raises(ValueError):
        unpack_snippet_export(issued, exported)


def test_check_annotation_needs_every_box():
    issued = dict(regions=[dict(id="a", kind="text", bbox_norm=[0, 0, 0.1, 0.1], text=""),
                           dict(id="b", kind="text", bbox_norm=[0, 0.2, 0.1, 0.3], text="")])
    page = dict(language="en", regions=[dict(issued["regions"][0], text="x")], cells=[], reading_order=[])
    with pytest.raises(ValueError):
        check_annotation(issued, page, [])
    check_annotation(issued, page, ["b"])


# ---------------------------------------------------------------- scoring


def gold_page():
    return dict(language="hu", regions=[
        dict(id="s1", kind="text", bbox_norm=[0.1, 0.1, 0.3, 0.12], text="vasútvonalak hossza"),
        dict(id="s2", kind="text", bbox_norm=[0.5, 0.2, 0.55, 0.22], text="7 668"),
    ], cells=[dict(table_id="s2", r=0, c=0, bbox_norm=[0.5, 0.2, 0.55, 0.22], text="7 668", value_num="7668",
                   unit=None, row_header=["A működtetett vasútvonalak"], col_header=["2000"], year=2000,
                   year_required=False)])


def test_scores_located_text_numbers_and_associations():
    perfect = dict(regions=[dict(bbox_norm=[0.05, 0.05, 0.9, 0.15], text="A működtetett vasútvonalak hossza, kilométer")],
                   cells=[dict(bbox_norm=[0.49, 0.195, 0.56, 0.225], text="7 668", value_num="7668",
                               row_header=["A működtetett vasútvonalak hossza, kilométer"], col_header=["2000"])])
    score = score_snippets(gold_page(), perfect)
    assert score["snippets_found"]["value"] == 1
    assert score["snippet_numbers"] == dict(numerator=1, denominator=1, value=1)
    assert score["associations"]["value"] == 1 and score["diacritic_misses"]["numerator"] == 0

    wrong = deepcopy(perfect)
    wrong["regions"][0]["text"] = "A mukodtetett vasutvonalak hossza"
    wrong["cells"][0].update(text="7 688", value_num="7688")
    bad = score_snippets(gold_page(), wrong)
    assert bad["snippets_found"]["numerator"] == 0 and bad["numbers_missing"] == 1
    assert bad["associations"]["numerator"] == 0 and bad["diacritic_misses"]["numerator"] > 0

    elsewhere = deepcopy(perfect)
    elsewhere["regions"][0]["bbox_norm"] = [0.1, 0.8, 0.3, 0.9]  # right words, wrong place
    assert score_snippets(gold_page(), elsewhere)["snippets_found"]["numerator"] == 1  # s2 only
    assert score_snippets(gold_page(), elsewhere, native=True)["snippets_found"]["numerator"] == 2


def test_recommend_requires_more_snippets_and_no_lost_numbers():
    def side(found, missing, assoc):
        return dict(snippets_found=dict(numerator=found), numbers_missing=missing, associations=dict(numerator=assoc))

    assert recommend([]) == "insufficient_support"
    assert recommend([dict(structural=side(9, 0, 3), text_layer=side(7, 0, 2))]) == "structural"
    assert recommend([dict(structural=side(9, 2, 3), text_layer=side(7, 0, 2))]) == "hybrid"
    assert recommend([dict(structural=side(7, 0, 3), text_layer=side(7, 0, 2))]) == "hybrid"


# ---------------------------------------------------------------- browser

# LA's cached offline Chromium fixtures.
from labelling.tests.conftest import browser, context, page  # noqa: E402,F401


def open_page(page, issued_and_selection, tmp_path):
    from railway_engine.evaluation.documents._snippet_page import build_snippet_page

    issued, selection = issued_and_selection
    briefings = dict(schema_version="railway-page-briefings/1", pages=dict(HU1=dict(
        publisher_en="Synthetic publisher", title_en="Synthetic title", what_this_page_shows="A test page.",
        table_title_en=None, glossary=[dict(printed="Reihe", english="Row")],
        metric_suggestions=["track length", "passenger-kilometres"], unit_suggestions=["km"])))
    path = build_snippet_page(issued, selection, tmp_path / "snippets.html", briefings=briefings)
    errors, requests = [], []
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("request", lambda r: requests.append(r.url) if r.url.startswith(("http:", "https:")) else None)
    page.goto(path.as_uri())
    return issued, path, errors, requests


def test_browser_flow_is_blind_keyboard_first_and_exports_an_accepted_file(page, issued_and_selection, tmp_path):
    from playwright.sync_api import expect

    issued, path, errors, requests = open_page(page, issued_and_selection, tmp_path)
    regions = issued["items"][0]["payload"]["data"]["regions"]
    expect(page.locator("#progress")).to_have_text(f"0 of {len(regions)} done")
    expect(page.locator("#answer")).to_have_value("")
    expect(page.locator("#answer")).to_be_focused()
    expect(page.locator("#labels")).to_be_hidden()
    # A number on a table page asks for its labels; Enter walks the fields.
    page.keyboard.type("1 335")
    expect(page.locator("#labels")).to_be_visible()
    page.keyboard.press("Enter")
    expect(page.locator("#row-label")).to_be_focused()
    page.keyboard.type("Reihe 0")
    page.keyboard.press("Enter")
    page.keyboard.type("2010")
    page.keyboard.press("Enter")
    expect(page.locator("#metric")).to_be_focused()
    # The metric is required before a number can be saved.
    page.keyboard.press("Enter")
    expect(page.locator("#msg")).to_contain_text("what this number measures")
    expect(page.locator("#progress")).to_have_text(f"0 of {len(regions)} done")
    options = page.eval_on_selector_all("#metric-list option", "o => o.map(x => x.value)")
    assert options == ["track length", "passenger-kilometres"]
    page.keyboard.type("track length")
    page.keyboard.press("Enter")
    expect(page.locator("#unit")).to_be_focused()
    page.keyboard.type("km")
    page.keyboard.press("Enter")
    expect(page.locator("#progress")).to_have_text(f"1 of {len(regions)} done")
    # Words do not ask for labels; Enter saves directly. Accent buttons insert.
    page.keyboard.type("Zeile")
    page.get_by_role("button", name="ö", exact=True).click()
    expect(page.locator("#answer")).to_have_value("Zeileö")
    page.keyboard.press("Enter")
    page.get_by_role("button", name="Can't read it").click()
    expect(page.locator("#progress")).to_have_text(f"3 of {len(regions)} done")
    # Empty Enter does not save.
    page.keyboard.press("Enter")
    expect(page.locator("#msg")).to_contain_text("Type what is in the box")
    # Back shows the saved answer; a reload resumes from the browser save.
    page.get_by_role("button", name="Back").click()
    expect(page.locator("#msg")).to_contain_text("unreadable")
    page.reload()
    expect(page.locator("#progress")).to_have_text(f"3 of {len(regions)} done")
    expect(page.locator("#meta")).to_contain_text("Box 3 of")
    page.get_by_role("button", name="Can't read it").click()
    for _ in range(len(regions) - 3):
        page.keyboard.type("Wort")
        page.keyboard.press("Enter")
    expect(page.locator("#finish")).to_be_visible()
    expect(page.locator("#finish-title")).to_have_text(f"All {len(regions)} boxes done")
    with page.expect_download() as download:
        page.get_by_role("button", name="Download my answers").first.click()
    assert download.value.suggested_filename == "snippet-labels.json"
    out = tmp_path / "snippet-labels.json"
    download.value.save_as(out)
    exported = json.loads(out.read_text())
    result = unpack_snippet_export(issued, exported)
    assert result["labelled"] == 1
    page_gold = result["confirmed_pages"][0]
    assert page_gold["regions"][0]["text"] == "1 335" and page_gold["regions"][1]["text"] == "Zeileö"
    assert page_gold["cells"][0]["row_header"] == ["Reihe 0"] and page_gold["cells"][0]["year"] == 2010
    assert exported["schema_version"] == "railway-snippet-export/2"
    assert exported["metrics"] == {issued["items"][0]["item_id"]: {regions[0]["id"]: dict(metric="track length", unit="km")}}
    assert page_gold["cells"][0]["unit"] == "km" and result["metrics"] == exported["metrics"]
    expect(page.locator("#briefing")).to_contain_text("Synthetic publisher")
    assert set(exported) == {"schema_version", "labels", "pages", "unreadable", "times_ms", "metrics"}
    assert exported["unreadable"][issued["items"][0]["item_id"]] == [regions[2]["id"]]
    assert all(v >= 0 for v in exported["times_ms"][issued["items"][0]["item_id"]].values())
    assert errors == [] and requests == []


def test_display_copies_only_when_page_is_too_big(issued_and_selection, tmp_path):
    from railway_engine.evaluation.documents._snippet_page import build_snippet_page

    issued, selection = issued_and_selection
    plain = build_snippet_page(issued, selection, tmp_path / "a.html", max_bytes=10**9).read_text()
    small = build_snippet_page(issued, selection, tmp_path / "b.html", max_bytes=1).read_text()
    assert "data:image/png" in plain and "data:image/jpeg" in small and "data:image/png" not in small
    assert issued["items"][0]["payload"]["data"]["image_sha_view"] in small  # key still names the original
    selection["pages"][0]["gold"]["image_sha_view"] = "0" * 64
    with pytest.raises(ValueError):
        build_snippet_page(issued, selection, tmp_path / "c.html")


def test_browser_number_rule_matches_python(page, issued_and_selection, tmp_path):
    open_page(page, issued_and_selection, tmp_path)
    cases = [("7 668", "hu"), ("168,83", "de"), ("1.204", "de"), ("7.2", "de"), ("1,234.5", "en"), ("2,500", "en"),
             ("−3,5", "de"), ("45%", "hu"), ("0,5", "hu"), ("Total", "en"), ("2020a)", "hu"), ("12 345", "hu"),
             ("0,0", "de"), ("-0", "en"), ("1.234.567", "de"), ("3.14159", "en")]
    js = page.evaluate("cases => cases.map(([t, l]) => numberValue(t, l))", cases)
    assert js == [number_value(t, lang) for t, lang in cases]


def test_import_command_routes_snippet_exports_through_review(issued_and_selection, tmp_path, monkeypatch):
    from contextlib import contextmanager

    from railway_engine.evaluation.documents import cli, preparation

    issued, _ = issued_and_selection
    regions = issued["items"][0]["payload"]["data"]["regions"]
    exported = typed_export(issued, {regions[0]["id"]: ("17 091", "Reihe 3", "2015")})
    seen = []

    class FakeReview:
        def import_return(self, data):
            seen.append(data)
            return {"accepted": 1}

    @contextmanager
    def fake():
        yield FakeReview()

    monkeypatch.setattr(cli, "configured_review", fake)
    (tmp_path / "bundle.json").write_text(json.dumps(issued))
    (tmp_path / "export.json").write_text(json.dumps(exported))
    config = tmp_path / "import.json"
    config.write_text(json.dumps(dict(bundle_path=str(tmp_path / "bundle.json"), export_path=str(tmp_path / "export.json"))))
    assert preparation.main(["import", "--config", str(config), "--out", str(tmp_path / "truth.json")]) == 0
    truth = json.loads((tmp_path / "truth.json").read_text())
    assert truth["sampler"] == snippets.SAMPLER and truth["labelled"] == 1
    assert seen == [exported["labels"]]
    assert (tmp_path / "truth.inputs" / (issued["items"][0]["item_id"] + ".json")).exists()
