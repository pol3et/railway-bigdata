"""Bounded, local Tesseract reads with immutable word evidence and no digit repair."""

import csv
import hashlib
import io
import json
import math
import subprocess
import unicodedata
from contextlib import closing, contextmanager
from contextvars import ContextVar

from railway_engine.documents.images.geometry import convert_box
from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.parse.safety import instruction_like

_bound_reader = ContextVar("railway_scan_reader", default=None)


def unavailable(status="unsupported_reader"):
    return {
        "words": [],
        "mean_conf": None,
        "word_artifact_sha": None,
        "blocks": [],
        "status": status,
    }


def docling_ocr_options(config):
    """Explicit Docling engine configuration; RapidOCR is never selected."""
    from docling.datamodel.pipeline_options import OcrMode, TesseractCliOcrOptions

    return TesseractCliOcrOptions(
        lang=config["languages"],
        scale=config["dpi"] / 72,
        mode=OcrMode.FULL_PAGE,
        tesseract_cmd="tesseract",
    )


def tesseract_words(image, config):
    """Use the same CLI engine as Docling's TesseractCliOcrOptions, with TSV confidence."""
    if config["engine"] != "tesseract":
        raise ValueError("unsupported OCR engine")
    options = docling_ocr_options(config)
    version = (
        subprocess.run(
            ["tesseract", "--version"], capture_output=True, check=True, timeout=10
        )
        .stdout.decode()
        .splitlines()[0]
        .split()[1]
    )
    if config["version"] != version:
        raise ValueError("configured Tesseract version differs from installed engine")
    languages = (
        subprocess.run(
            ["tesseract", "--list-langs"], capture_output=True, check=True, timeout=10
        )
        .stdout.decode()
        .splitlines()
    )
    if not set(config["languages"]) <= set(languages):
        raise ValueError("configured OCR language pack unavailable")
    output = subprocess.run(
        [
            options.tesseract_cmd,
            "stdin",
            "stdout",
            "-l",
            "+".join(options.lang),
            "--dpi",
            str(config["dpi"]),
            "tsv",
        ],
        input=image,
        capture_output=True,
        check=True,
        timeout=120,
    ).stdout
    if len(output) > 20_000_000:
        raise ValueError("OCR output limit")
    words = []
    for row in csv.DictReader(
        io.StringIO(output.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE
    ):
        if row["level"] != "5" or not row["text"].strip():
            continue
        x, y, w, h = (int(row[key]) for key in ("left", "top", "width", "height"))
        confidence = float(row["conf"])
        if confidence < 0:
            continue
        words.append(
            {
                "text": row["text"],
                "bbox": [x, y, x + w, y + h],
                "confidence": confidence,
            }
        )
    return words


class ScanReader:
    def __init__(
        self, storage, *, actor_context, run_id, source_id=None, backend=tesseract_words
    ):
        self.storage, self.actor_context = storage, actor_context
        self.run_id, self.source_id, self.backend = run_id, source_id, backend

    def read_scan_page(self, artifact_sha, page_no, ocr_config):
        validate(
            "internal-ports",
            {
                "artifact_sha": artifact_sha,
                "page_no": page_no,
                "ocr_config": ocr_config,
            },
            "ReadScanPageRequest",
        )
        if ocr_config["engine"] != "tesseract" or set(ocr_config["languages"]) != {
            "hun",
            "deu",
            "eng",
        }:
            return unavailable()
        import pypdfium2 as pdfium

        with self.storage.open(
            artifact_sha,
            {
                "purpose": "parse",
                "evidence_id": None,
                "actor_context": self.actor_context,
            },
        ) as stream:
            data = stream.read(100_000_001)
        if len(data) > 100_000_000:
            raise ValueError("document byte limit")
        with pdfium.PdfDocument(data) as pdf:
            if page_no > len(pdf):
                raise ValueError("page outside document")
            with closing(pdf[page_no - 1]) as page:
                with closing(page.get_textpage()) as textpage:
                    if textpage.get_text_range().strip():
                        return unavailable()
                width, height = page.get_size()
                scale = ocr_config["dpi"] / 72
                if width * height * scale * scale > 40_000_000:
                    raise ValueError("OCR pixel limit")
                bitmap = page.render(scale=scale)
                try:
                    image = bitmap.to_pil()
                    pixel_width, pixel_height = image.size
                    stream = io.BytesIO()
                    image.save(stream, format="PNG")
                    image.close()
                finally:
                    bitmap.close()
        try:
            proposed = self.backend(stream.getvalue(), ocr_config)
        except (FileNotFoundError, subprocess.CalledProcessError):
            return unavailable()
        words = []
        for word in proposed:
            if len(words) >= 50000:
                raise ValueError("OCR word limit")
            confidence = word["confidence"]
            if (
                isinstance(confidence, bool)
                or not math.isfinite(confidence)
                or not 0 <= confidence <= 100
            ):
                raise ValueError("invalid OCR confidence")
            x0, y0, x1, y1 = word["bbox"]
            if not (0 <= x0 < x1 <= pixel_width and 0 <= y0 < y1 <= pixel_height):
                raise ValueError("OCR box outside page")
            region = convert_box(
                [
                    x0 * width / pixel_width,
                    y0 * height / pixel_height,
                    x1 * width / pixel_width,
                    y1 * height / pixel_height,
                ],
                cropbox=[0, 0, width, height],
                page_no=page_no,
                origin="display_top_left",
            )
            words.append(
                {
                    "text": unicodedata.normalize("NFC", word["text"]),
                    "bbox": region["bbox"],
                    "bbox_norm": region["bbox_norm"],
                    "confidence": confidence,
                }
            )
        mean = sum(w["confidence"] for w in words) / len(words) if words else None
        accent_error = any(any(char in w["text"] for char in "ôõûũ") for w in words)
        needs_review = mean is None or mean < 70 or accent_error
        blocks = []
        if words:
            text = " ".join(w["text"] for w in words)
            box = [
                min(w["bbox"][0] for w in words),
                min(w["bbox"][1] for w in words),
                max(w["bbox"][2] for w in words),
                max(w["bbox"][3] for w in words),
            ]
            region = dict(
                kind="pdf",
                **convert_box(
                    box,
                    cropbox=[0, 0, width, height],
                    page_no=page_no,
                    origin="display_top_left",
                ),
            )
            flags = ["low_ocr_confidence"] if needs_review else []
            if instruction_like(text):
                flags.append("instruction_like")
            blocks.append(
                {
                    "block_id": hashlib.sha256(
                        f"{artifact_sha}:{page_no}:ocr".encode()
                    ).hexdigest(),
                    "kind": "paragraph",
                    "level": None,
                    "text": text,
                    "text_raw": " ".join(w["text"] for w in proposed),
                    "lang": "hu" if any(c in text for c in "őűŐŰ") else "und",
                    "order": 0,
                    "heading_path": [],
                    "parent_block_id": None,
                    "regions": [region],
                    "char_span": {"start": 0, "end": len(text)},
                    "source_reader": "ocr",
                    "reader_version": "tesseract/" + ocr_config["version"],
                    "strength": "ocr_read",
                    "ocr_conf": mean / 100,
                    "flags": flags,
                    "table_id": None,
                    "figure_id": None,
                }
            )
        result = {
            "words": words,
            "mean_conf": mean,
            "word_artifact_sha": None,
            "blocks": blocks,
            "status": "needs_review" if needs_review else "accepted",
        }
        validate("internal-ports", result, "ScanPageResult")
        source_id = self.source_id
        if source_id is None:
            with self.storage.db.cursor() as cursor:
                row = cursor.execute(
                    "SELECT source_id FROM raw.artifact WHERE sha256=%s",
                    (artifact_sha,),
                ).fetchone()
                source_id = row["source_id"] if isinstance(row, dict) else row[0]
        payload = json.dumps(
            {
                "schema_version": "ocr-words/1",
                "artifact_sha": artifact_sha,
                "page_no": page_no,
                "config": ocr_config,
                "words": words,
                "mean_conf": mean,
                "hungarian_accent_suspects": sum(
                    any(c in w["text"] for c in "ôõûũ") for w in words
                ),
            },
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
        stored = self.storage.put(
            io.BytesIO(payload),
            {
                "source_id": str(source_id),
                "artifact_class": "ocr_words",
                "durability": "regenerable",
                "retention_class": "regenerable",
                "source_artifact_sha": artifact_sha,
                "run_id": str(self.run_id),
                "media_type": "application/json",
            },
        )
        result["word_artifact_sha"] = stored["sha256"]
        return validate("internal-ports", result, "ScanPageResult")


@contextmanager
def bind_scan_reader(reader):
    token = _bound_reader.set(reader)
    try:
        yield
    finally:
        _bound_reader.reset(token)


def read_scan_page(artifact_sha, page_no, ocr_config):
    reader = _bound_reader.get()
    if reader is None:
        validate(
            "internal-ports",
            {
                "artifact_sha": artifact_sha,
                "page_no": page_no,
                "ocr_config": ocr_config,
            },
            "ReadScanPageRequest",
        )
        return unavailable()
    return reader.read_scan_page(artifact_sha, page_no, ocr_config)
