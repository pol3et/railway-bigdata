"""Named local readers. Only R1 receives gold geometry; neither receives gold text."""

import hashlib
import io
import importlib.metadata
import re
from time import monotonic
from pathlib import Path
from uuid import uuid4

from railway_engine.documents.parse.structure import DocumentParser
from railway_engine.documents.parse.geometry import PageGeometry
from railway_engine.documents.tables.normalize import TableNormalizer
from railway_engine.documents.tables.numbers import parse_number
from railway_engine.documents.tables.quality import whole_visible_word


class BytesSource:
    def __init__(self, data):
        self.data = data

    def open(self, sha, options):
        if hashlib.sha256(self.data).hexdigest() != sha:
            raise ValueError("source identity")
        return io.BytesIO(self.data)


def boundary(data, page, deadline):
    if monotonic() >= deadline:
        raise TimeoutError("reader deadline")
    if len(data) > 100_000_000 or len(page.get("cells", [])) > 10000:
        raise ValueError("reader input limit")


def handoff(data, page):
    return dict(
        artifact_sha256=hashlib.sha256(data).hexdigest(),
        media_type="application/pdf",
        source_url=page.get("source_url", "https://example.invalid/measurement"),
        captured_at=page.get("captured_at", "2026-11-16T00:00:00Z"),
        language_hint=page["language"],
        doc_type_hint="report",
        retention="original_bytes",
        display="full",
        rights_case="R0",
        priority_class="scheduled",
        trigger="batch",
        pages=[page["page_no"]],
        conversation_id=None,
        turn_id=None,
        context=dict(
            workspace_id=str(uuid4()),
            request_id=str(uuid4()),
            user_id=None,
            conversation_id=None,
            agent_run_id=None,
            turn_id=None,
            root_run_id=None,
        ),
    )


class TextLayerReader:
    name = "text_layer"

    def __init__(self):
        self.revision = "pdfplumber/" + importlib.metadata.version("pdfplumber")

    def read(self, data, page, *, deadline):
        boundary(data, page, deadline)
        started = monotonic()
        source = BytesSource(data)
        h = handoff(data, page)
        parser = DocumentParser(source, h, run_id=str(uuid4()), reader=self)
        draft = parser.parse_structure(
            h["artifact_sha256"],
            dict(
                media_type="application/pdf",
                language_hint=page["language"],
                doc_type_hint="report",
                page_range=[page["page_no"]],
            ),
            dict(
                mode="batch",
                max_rung="R1",
                vision_token_budget=0,
                deadline_s=max(1, int(deadline - monotonic())),
            ),
        )
        import pdfplumber

        with pdfplumber.open(io.BytesIO(data)) as pdf:
            p = pdf.pages[page["page_no"] - 1]
            geometry = PageGeometry(p)
            words = []
            for word in p.extract_words():
                if not whole_visible_word(word, geometry):
                    continue
                try:
                    box, norm = geometry.box(
                        [word["x0"], word["top"], word["x1"], word["bottom"]],
                        "PDFPLUMBER",
                    )
                except ValueError:
                    continue
                words.append((word["text"], box, norm))
        # R1's cell grid is explicitly conditional on gold boxes and coordinates.
        tables = {}
        for g in page.get("cells", []):
            box = [
                g["bbox_norm"][0] * geometry.width,
                g["bbox_norm"][1] * geometry.height,
                g["bbox_norm"][2] * geometry.width,
                g["bbox_norm"][3] * geometry.height,
            ]
            text = " ".join(
                t
                for t, b, n in words
                if box[0] <= b[0]
                and b[2] <= box[2]
                and box[1] <= b[1]
                and b[3] <= box[3]
            )
            is_header = (
                bool(text)
                and parse_number(text, page["language"], "generic")["value_num"] is None
            )
            c = dict(
                r=g["r"],
                c=g["c"],
                rowspan=1,
                colspan=1,
                text_raw=text,
                text_norm=text,
                is_header=is_header,
                bbox=box,
                bbox_norm=g["bbox_norm"],
                row_path=[],
                col_path=[],
                value_kind="text",
                value_num=None,
                unit=None,
                scale=None,
                unit_source="unknown",
                symbol_raw=None,
                missing_reason=None,
                publisher_status=None,
                locale=page["language"],
                footnote_refs=[],
                source="text_layer",
                strength="text_layer_unchecked",
                flags=[],
            )
            tables.setdefault(g["table_id"], []).append(c)
        draft["tables"] = []
        for key, cells in tables.items():
            bid = "gold-geometry-" + key
            text = "\n".join(c["text_raw"] for c in cells)
            draft["blocks"].append(
                dict(
                    block_id=bid,
                    kind="table",
                    level=None,
                    text=text,
                    text_raw=text,
                    lang=page["language"],
                    order=len(draft["blocks"]),
                    heading_path=[],
                    parent_block_id=None,
                    regions=[
                        dict(
                            kind="pdf",
                            page_no=page["page_no"],
                            bbox=[0, 0, geometry.width, geometry.height],
                            bbox_norm=[0, 0, 1, 1],
                            coord="top_left",
                        )
                    ],
                    char_span=dict(start=0, end=len(text)),
                    source_reader=self.name,
                    reader_version=self.revision,
                    strength="text_layer_unchecked",
                    ocr_conf=None,
                    flags=[],
                    table_id=key,
                    figure_id=None,
                )
            )
            draft["tables"].append(
                dict(
                    table_id=key,
                    block_id=bid,
                    title=None,
                    pages=[page["page_no"]],
                    cells=cells,
                    checks=[],
                    unit_source=None,
                )
            )
        return project(
            draft,
            source,
            page,
            self.name,
            self.revision,
            started,
            deadline,
            conditional=True,
        )


class StructuralReader:
    name = "structural"

    def __init__(self, artifacts_path):
        from railway_engine.documents.parse.readers import DoclingReader

        self.reader = DoclingReader(artifacts_path)
        self.revision = model_revision(self.reader.version, artifacts_path)

    def read(self, data, page, *, deadline):
        boundary(data, page, deadline)
        started = monotonic()
        source = BytesSource(data)
        h = handoff(data, page)
        parser = DocumentParser(source, h, run_id=str(uuid4()), reader=self.reader)
        draft = parser.parse_structure(
            h["artifact_sha256"],
            dict(
                media_type="application/pdf",
                language_hint=page["language"],
                doc_type_hint="report",
                page_range=[page["page_no"]],
            ),
            dict(
                mode="batch",
                max_rung="R2",
                vision_token_budget=0,
                deadline_s=max(1, int(deadline - monotonic())),
            ),
        )
        return project(
            draft,
            source,
            page,
            self.name,
            self.revision,
            started,
            deadline,
            conditional=False,
        )


def project(draft, source, page, reader, revision, started, deadline, *, conditional):
    normalized = TableNormalizer(source).normalize_tables(
        draft,
        dict(
            locale=page["language"],
            publisher_family=page.get("publisher_family", "generic"),
            symbol_policy_version="1",
        ),
    )
    boundary(b"", page, deadline)
    cells = []
    for table in normalized["tables"]:
        for c in table["cells"]:
            years = set(
                re.findall(
                    r"(?<!\d)(?:18|19|20|21)\d{2}(?!\d)",
                    " ".join(c["row_path"] + c["col_path"]),
                )
            )
            cells.append(
                dict(
                    c,
                    table_id=table["table_id"],
                    text=c["text_raw"],
                    row_header=c["row_path"],
                    col_header=c["col_path"],
                    year=int(next(iter(years))) if len(years) == 1 else None,
                )
            )
    regions = [
        dict(
            id=b["block_id"],
            kind=b["kind"],
            block_kind=b["kind"],
            text=b["text"],
            bbox_norm=b["regions"][0]["bbox_norm"],
        )
        for b in draft["blocks"]
        if b["regions"] and not b["block_id"].startswith("gold-geometry-")
    ]
    return dict(
        reader=reader,
        revision=revision,
        cells=cells,
        regions=regions,
        status=next(
            p["status"] for p in draft["pages"] if p["page_no"] == page["page_no"]
        ),
        retention=draft["source"]["retention"],
        elapsed_s=monotonic() - started,
        conditional_on_gold_boxes=conditional,
        draft=draft,
        normalized=normalized,
    )


def model_revision(version, artifacts_path):
    """Pin actual local model weights and configuration as well as package code."""
    root = Path(artifacts_path)
    digest = hashlib.sha256()
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix not in {
            ".safetensors",
            ".pt",
            ".bin",
            ".json",
            ".yaml",
            ".yml",
        }:
            continue
        digest.update(str(path.relative_to(root)).encode() + b"\0")
        file_digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                file_digest.update(block)
        digest.update(file_digest.digest())
    return version + "+" + digest.hexdigest()
