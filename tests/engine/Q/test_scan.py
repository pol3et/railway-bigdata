import hashlib
import json

from railway_engine.documents.parse.contracts import validate

from .conftest import MemoryStorage, synthetic_pdf


def scan(config, words, text=""):
    from railway_engine.documents.tables import ScanReader

    data = synthetic_pdf(text)
    storage = MemoryStorage(data)
    calls = []

    def backend(image, config):
        calls.append(config)
        return words

    reader = ScanReader(
        storage,
        actor_context={},
        run_id="00000000-0000-4000-8000-000000000001",
        source_id="00000000-0000-4000-8000-000000000002",
        backend=backend,
    )
    result = reader.read_scan_page(hashlib.sha256(data).hexdigest(), 1, config)
    return result, storage, calls


def test_scan_word_confidence_and_diacritics(ocr_config):
    result, store, calls = scan(
        ocr_config,
        [
            {"text": "árvíztűrő", "bbox": [100, 100, 400, 150], "confidence": 92},
            {"text": "tükörfúrógép", "bbox": [410, 100, 750, 150], "confidence": 88},
        ],
    )
    assert calls[0]["languages"] == ["hun", "deu", "eng"]
    assert result["mean_conf"] == 90
    assert result["words"][0]["text"] == "árvíztűrő"
    assert result["blocks"][0]["strength"] == "ocr_read"
    assert (
        json.loads(store.data[result["word_artifact_sha"]])["words"] == result["words"]
    )
    assert store.metadata[0]["source_artifact_sha"]
    validate("internal-ports", result, "ScanPageResult")


def test_born_digital_not_ocred(ocr_config):
    result, store, calls = scan(ocr_config, [], text="Born digital evidence 123.45 EUR")
    assert calls == [] and store.metadata == []
    assert result["status"] == "unsupported_reader"


def test_low_confidence_not_verdict_evidence(ocr_config):
    from railway_engine.documents.tables import verdict_eligible

    result, _, _ = scan(
        ocr_config, [{"text": "cost", "bbox": [100, 100, 200, 150], "confidence": 50}]
    )
    assert result["status"] == "needs_review"
    assert "low_ocr_confidence" in result["blocks"][0]["flags"]
    assert not verdict_eligible("ocr_read", "accepted", "original_bytes", flags=[])
    assert not verdict_eligible("text_layer_verified", "needs_review", "original_bytes", flags=[])
    assert verdict_eligible("text_layer_verified", "accepted", "original_bytes", flags=[])


def test_accent_errors_are_flagged_not_repaired(ocr_config):
    result, _, _ = scan(
        ocr_config, [{"text": "tûrõ", "bbox": [100, 100, 200, 150], "confidence": 99}]
    )
    assert result["status"] == "needs_review"
    assert result["words"][0]["text"] == "tûrõ"


def test_empty_scan_stays_reviewable(ocr_config):
    result, store, _ = scan(ocr_config, [])
    assert result["status"] == "needs_review" and result["mean_conf"] is None
    assert result["word_artifact_sha"] in store.data


def test_docling_uses_tesseract_with_three_languages(ocr_config):
    from railway_engine.documents.tables.scan import docling_ocr_options

    options = docling_ocr_options(ocr_config)
    assert options.kind == "tesseract"
    assert options.lang == ["hun", "deu", "eng"]
    assert options.scale == 300 / 72


def test_actual_tesseract_hungarian_scan(monkeypatch, request):
    """Real Tesseract/package test; known synthetic text, not corpus accuracy."""
    import io
    import subprocess

    from PIL import Image, ImageDraw, ImageFont

    import railway_engine.documents.tables.scan as module
    from railway_engine.documents.tables import ScanReader

    import os
    from pathlib import Path
    local=os.environ.get("RAIL_TEST_OCR_LOCAL")=="1"
    container=None if local else request.getfixturevalue("ocr_container")
    run = subprocess.run
    if local:
        actual_version=run(["tesseract","--version"],capture_output=True,check=True).stdout.decode().splitlines()[0]
        assert actual_version=="tesseract 5.3.0"
        languages=run(["tesseract","--list-langs"],capture_output=True,check=True).stdout.decode().splitlines()
        assert {"hun","deu","eng"}<=set(languages)
        font=Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf").read_bytes()
    else:
        font=run(["docker","exec",container,"cat","/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
            capture_output=True,check=True).stdout
    raster = Image.new("RGB", (2200, 400), "white")
    ImageDraw.Draw(raster).text(
        (70, 120),
        "árvíztűrő tükörfúrógép 1234,50 EUR",
        font=ImageFont.truetype(io.BytesIO(font), 70),
        fill="black",
    )
    pdf = io.BytesIO()
    raster.save(pdf, format="PDF", resolution=150)
    data = pdf.getvalue()

    def docker_tesseract(args, **kwargs):
        assert args[0] == "tesseract"
        return run(args if local else ["docker", "exec", "-i", container, *args], **kwargs)

    monkeypatch.setattr(module.subprocess, "run", docker_tesseract)
    storage = MemoryStorage(data)
    reader = ScanReader(
        storage,
        actor_context={},
        run_id="00000000-0000-4000-8000-000000000001",
        source_id="00000000-0000-4000-8000-000000000002",
    )
    result = reader.read_scan_page(
        hashlib.sha256(data).hexdigest(),
        1,
        {
            "engine": "tesseract",
            "version": "5.3.0",
            "languages": ["hun", "deu", "eng"],
            "dpi": 300,
        },
    )
    actual = [w["text"] for w in result["words"]]
    # Count recognition errors; never repair OCR to match a reference.
    assert "tükörfúrógép" in actual and "1234,50" in actual
    assert result["mean_conf"] >= 70
    print(
        json.dumps(
            {
                "profile": "synthetic Tesseract 5.3.0",
                "words": actual,
                "mean_conf": result["mean_conf"],
                "hungarian_reference_words_correct": sum(
                    x in actual for x in ["árvíztűrő", "tükörfúrógép"]
                ),
                "denominator": 2,
                "hungarian_diacritic_words_correct": int(actual[0] == "árvíztűrő"),
                "diacritic_denominator": 1,
            },
            ensure_ascii=False,
        )
    )
