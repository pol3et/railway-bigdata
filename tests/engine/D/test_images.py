"""Behavioral oracles: rotated CropBox, actual glyph pixels, policies and register."""

import io
import json
import math
from pathlib import Path

import pypdfium2 as pdfium
import pytest
from jsonschema import Draft202012Validator
from PIL import Image


def test_rotated_cropbox_conversion(api):
    region = api.convert_box(
        [60, 90, 120, 120], cropbox=[20, 30, 220, 330], rotation=90, page_no=1
    )
    assert region == {
        "page_no": 1,
        "bbox": [60, 40, 90, 100],
        "bbox_norm": [0.2, 0.2, 0.3, 0.5],
        "coord": "top_left",
    }


def test_nonzero_cropbox_conversion(api):
    region = api.convert_box([60, 90, 120, 120], cropbox=[20, 30, 220, 330])
    assert region["bbox"] == [40, 210, 100, 240]
    assert region["bbox_norm"] == [0.2, 0.7, 0.5, 0.8]
    top = api.convert_box(
        [60, 240, 120, 270],
        cropbox=[20, 30, 220, 330],
        origin="top_left",
        source_height=360,
    )
    assert top == region


@pytest.mark.parametrize(
    "rotation,want", [(180, [100, 60, 160, 90]), (270, [210, 100, 240, 160])]
)
def test_other_rotations(api, rotation, want):
    assert (
        api.convert_box(
            [60, 90, 120, 120], cropbox=[20, 30, 220, 330], rotation=rotation
        )["bbox"]
        == want
    )


@pytest.mark.parametrize(
    "box", [[0, 0, 0, 1], [2, 0, 1, 1], [0, 0, math.nan, 1], [0, 0, math.inf, 1]]
)
def test_invalid_geometry_refused(api, box):
    with pytest.raises(ValueError):
        api.convert_box(box, cropbox=[0, 0, 200, 300])


def read_image(env, sha):
    with env["store"].open(
        sha, {"purpose": "verify", "evidence_id": None, "actor_context": env["actor"]}
    ) as f:
        return Image.open(io.BytesIO(f.read())).convert("RGB")


def test_image_dimensions_match_dpi(env):
    manifest = env["service"].render_pages(**env["request"])
    schema = json.loads(
        (
            Path(__file__).resolve().parents[3]
            / "contracts/schema/internal-ports.schema.json"
        ).read_text()
    )
    Draft202012Validator(schema["$defs"]["PageImageManifest"]).validate(manifest)
    assert len(manifest["pages"]) == 3
    for page, dims in zip(manifest["pages"], [(200, 300), (300, 200), (300, 200)]):
        assert (page["width_pt"], page["height_pt"]) == dims
        for size, dpi in [("thumb", 36), ("view", 150)]:
            image = read_image(env, page["image_sha_" + size])
            for actual, pt in zip(image.size, dims):
                assert abs(actual - pt * dpi / 72) <= 1


def test_known_word_boxes_cover_words(api, env, pdf_bytes):
    manifest = env["service"].render_pages(**env["request"])
    with pdfium.PdfDocument(pdf_bytes) as pdf:
        for n, info in enumerate(manifest["pages"]):
            page = pdf[n]
            text = page.get_textpage()
            image = read_image(env, info["image_sha_view"])
            mask = Image.new("1", image.size)
            from PIL import ImageDraw

            draw = ImageDraw.Draw(mask)
            # Three independently located text-layer words on each of three pages.
            for start, end in [(0, 5), (6, 10), (11, 16)]:
                chars = [text.get_charbox(i) for i in range(start, end)]
                box = [
                    min(c[0] for c in chars),
                    min(c[1] for c in chars),
                    max(c[2] for c in chars),
                    max(c[3] for c in chars),
                ]
                region = api.convert_box(
                    box, cropbox=page.get_bbox(), rotation=page.get_rotation()
                )
                x0, y0, x1, y1 = region["bbox_norm"]
                pixels = (
                    math.floor(x0 * image.width) - 1,
                    math.floor(y0 * image.height) - 1,
                    math.ceil(x1 * image.width) + 1,
                    math.ceil(y1 * image.height) + 1,
                )
                assert min(image.crop(pixels).convert("L").tobytes()) < 80
                draw.rectangle(pixels, fill=1)
            # Every glyph pixel must be covered; misplaced boxes cannot pass by touching one letter.
            assert all(
                in_box
                for ink, in_box in zip(
                    image.convert("L").tobytes(), mask.convert("L").tobytes()
                )
                if ink < 80
            )
            text.close()
            page.close()


def test_public_report_full_image(api, env):
    manifest = env["service"].render_pages(**env["request"])
    png = env["service"].page_image(
        manifest, 1, "view", display="full", retention="original_bytes"
    )
    with env["store"].open(
        manifest["pages"][0]["image_sha_view"],
        {"purpose": "verify", "evidence_id": None, "actor_context": env["actor"]},
    ) as original:
        assert png == original.read()
    assert Image.open(io.BytesIO(png)).size == (417, 625)


def test_excerpt_and_link_only_policy(api, env):
    manifest = env["service"].render_pages(**env["request"])
    region = {
        "page_no": 1,
        "bbox": [20, 220, 65, 240],
        "bbox_norm": [0.1, 220 / 300, 0.325, 0.8],
        "coord": "top_left",
    }
    masked = env["service"].page_image(
        manifest,
        1,
        "view",
        display="excerpt",
        retention="original_bytes",
        regions=[region],
    )
    image = Image.open(io.BytesIO(masked)).convert("RGB")
    full = read_image(env, manifest["pages"][0]["image_sha_view"])
    assert image.getpixel((0, 0)) == (224, 224, 224)
    assert image.getpixel((40, 480)) == full.getpixel((40, 480))
    # Only the cited box + 8pt survives; the second/third words remain masked.
    assert image.getpixel((220, 480)) == (224, 224, 224)
    for kwargs in [
        {"display": "link_only", "retention": "original_bytes"},
        {"display": "excerpt", "retention": "original_bytes"},
        {
            "display": "excerpt",
            "retention": "original_bytes",
            "regions": [region],
            "size": "thumb",
        },
        {"display": "full", "retention": "metadata_only"},
        {"display": "full", "retention": "excerpt_only"},
    ]:
        size = kwargs.pop("size", "view")
        with pytest.raises(api.DisplayNotAllowed):
            env["service"].page_image(manifest, 1, size, **kwargs)
    assert api.html_excerpt("Cited passage", "https://example.invalid/news") == {
        "quote_exact": "Cited passage",
        "publisher_url": "https://example.invalid/news",
        "images": [],
    }


def test_registered_images_and_reproducible_hashes(env):
    first = env["service"].render_pages(**env["request"])
    second = env["service"].render_pages(**env["request"])
    assert first == second
    hashes = {
        p["image_sha_" + size] for p in first["pages"] for size in ("thumb", "view")
    }
    rows = (
        env["db"]
        .execute(
            "SELECT sha256,source_artifact_sha,source_id,retention_class FROM raw.artifact WHERE sha256=ANY(%s)",
            (list(hashes),),
        )
        .fetchall()
    )
    assert len(rows) == len(hashes)
    assert all(
        str(row[1]) == first["artifact_sha"]
        and str(row[2]) == env["original"]["source_id"]
        and row[3] == "regenerable"
        for row in rows
    )
    assert env["db"].execute("SELECT count(*) FROM doc.page").fetchone()[0] == 0


def test_renderer_version_mismatch_refused(env):
    request = env["request"] | {
        "renderer_config": env["request"]["renderer_config"] | {"version": "wrong"}
    }
    with pytest.raises(ValueError):
        env["service"].render_pages(**request)


def test_mask_never_reveals_outside_citation_margin(api, env):
    manifest = env["service"](env["request"])
    region = {
        "page_no": 1,
        "bbox": [20, 220, 65, 240],
        "bbox_norm": [0.1, 220 / 300, 0.325, 0.8],
        "coord": "top_left",
    }
    image = Image.open(
        io.BytesIO(
            env["service"].page_image(
                manifest,
                1,
                "view",
                display="excerpt",
                retention="original_bytes",
                regions=[region],
            )
        )
    )
    full = read_image(env, manifest["pages"][0]["image_sha_view"])
    # Hand-calculated bounds: (box +/- 8 points) at 417/200 x 625/300.
    for y in range(image.height):
        for x in range(image.width):
            if 25 <= x < 153 and 441 <= y < 517:
                assert image.getpixel((x, y)) == full.getpixel((x, y))
            else:
                assert image.getpixel((x, y)) == (224, 224, 224)


def test_mask_rejects_wrong_page_and_disagreeing_boxes(api, env):
    manifest = env["service"](env["request"])
    for region in [
        {
            "page_no": 2,
            "bbox": [20, 220, 65, 240],
            "bbox_norm": [0.1, 0.7, 0.3, 0.8],
            "coord": "top_left",
        },
        {
            "page_no": 1,
            "bbox": [20, 220, 65, 240],
            "bbox_norm": [0, 0, 1, 1],
            "coord": "top_left",
        },
    ]:
        with pytest.raises(api.DisplayNotAllowed):
            env["service"].page_image(
                manifest,
                1,
                "view",
                display="excerpt",
                retention="original_bytes",
                regions=[region],
            )


def test_shared_rotated_pdf_and_scan(api, env):
    fixture = (
        Path(__file__).resolve().parents[3]
        / "tests/fixtures/contracts/sources/rotated-cropbox.pdf"
    )
    with fixture.open("rb") as stream:
        stored = env["store"].put(
            stream,
            {
                "source_id": env["original"]["source_id"],
                "artifact_class": "document_original",
                "durability": "original",
                "retention_class": "original",
                "source_artifact_sha": None,
                "run_id": str(env["run_id"]),
                "media_type": "application/pdf",
            },
        )
    result = env["service"].render_pages(stored["sha256"], api.renderer_config())
    assert [
        (p["width_pt"], p["height_pt"], p["rotation"]) for p in result["pages"]
    ] == [(300, 200, 90), (240, 360, 0)]
    assert all(
        read_image(env, p["image_sha_view"]).getextrema()[0][0] < 255
        for p in result["pages"]
    )


def test_missing_original_is_explicit(env):
    from railway_engine.storage import ArtifactUnavailable

    with pytest.raises(ArtifactUnavailable):
        env["service"].render_pages("f" * 64, env["request"]["renderer_config"])
    assert (
        env["db"]
        .execute("SELECT count(*) FROM raw.artifact WHERE artifact_class='page_image'")
        .fetchone()[0]
        == 0
    )


def test_renderer_pixel_budget_refuses_large_allocation(api, env):
    service = api.PageImages(
        env["store"], actor_context=env["actor"], run_id=env["run_id"], max_pixels=100
    )
    with pytest.raises(ValueError, match="pixel budget"):
        service(env["request"])
    assert (
        env["db"]
        .execute("SELECT count(*) FROM raw.artifact WHERE artifact_class='page_image'")
        .fetchone()[0]
        == 0
    )
