import copy
from io import BytesIO

"""Synthetic PDF and provider fixtures: never course evidence."""

import hashlib
import io
import sys
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
TEXT = "The railway report records the project cost as 123.45 EUR. The audit preserves the original words and numbers."


@pytest.fixture
def pdf_bytes():
    writer = PdfWriter()
    font = writer._add_object(
        DictionaryObject(
            {
                NameObject("/Type"): NameObject("/Font"),
                NameObject("/Subtype"): NameObject("/Type1"),
                NameObject("/BaseFont"): NameObject("/Helvetica"),
            }
        )
    )
    for lines in [
        ("Railway audit", TEXT, "Figure 1: Project overview"),
        ("Second page", TEXT),
        (),
    ]:
        page = writer.add_blank_page(600, 800)
        page[NameObject("/Resources")] = DictionaryObject(
            {NameObject("/Font"): DictionaryObject({NameObject("/F1"): font})}
        )
        stream = DecodedStreamObject()
        stream.set_data(
            (
                "BT /F1 9 Tf 30 750 Td "
                + " ".join(f"({line}) Tj 0 -30 Td" for line in lines)
                + " ET"
            ).encode()
        )
        page[NameObject("/Contents")] = writer._add_object(stream)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@pytest.fixture
def handoff(pdf_bytes):
    return {
        "artifact_sha256": hashlib.sha256(pdf_bytes).hexdigest(),
        "media_type": "application/pdf",
        "source_url": "https://example.invalid/synthetic.pdf",
        "captured_at": "2026-11-01T00:00:00Z",
        "language_hint": "en",
        "doc_type_hint": "audit_report",
        "retention": "original_bytes",
        "display": "full",
        "rights_case": "R0",
        "priority_class": "scheduled",
        "trigger": "batch",
        "pages": None,
        "conversation_id": None,
        "turn_id": None,
        "context": {
            "workspace_id": "00000000-0000-0000-0000-000000000001",
            "request_id": str(uuid4()),
            "user_id": None,
            "conversation_id": None,
            "agent_run_id": None,
            "turn_id": None,
            "root_run_id": None,
        },
    }


class BytesSource:
    """Read-only synthetic bytes for parser unit tests; publication uses real R."""

    def __init__(self, data):
        self.data = {hashlib.sha256(data).hexdigest(): data}

    def open(self, sha256, options):
        assert options["purpose"] in {"parse", "replay"}
        return io.BytesIO(self.data[sha256])


class LayoutFixture:
    """Synthetic Docling export; unit tests do not claim local model accuracy."""

    version = "synthetic-layout/1"

    def read_page(self, data, page_no, deadline_s):
        import pdfplumber

        with pdfplumber.open(io.BytesIO(data)) as pdf:
            page = pdf.pages[page_no - 1]
            lines = page.extract_text_lines()
            return {
                "texts": [
                    {
                        "label": "section_header"
                        if i == 0
                        else "caption"
                        if line["text"].startswith("Figure")
                        else "text",
                        "text": line["text"],
                        "prov": [
                            {
                                "page_no": page_no,
                                "bbox": {
                                    "l": line["x0"],
                                    "t": line["top"],
                                    "r": line["x1"],
                                    "b": line["bottom"],
                                    "coord_origin": "TOPLEFT",
                                },
                            }
                        ],
                    }
                    for i, line in enumerate(lines)
                ],
                "tables": [],
                "pictures": [],
                "body": {
                    "children": [{"$ref": f"#/texts/{i}"} for i in range(len(lines))]
                },
            }


@pytest.fixture
def parser(pdf_bytes, handoff):
    from railway_engine.documents.parse import DocumentParser

    return DocumentParser(
        BytesSource(pdf_bytes), handoff, run_id=str(uuid4()), reader=LayoutFixture()
    )


@pytest.fixture
def hints():
    return {
        "media_type": "application/pdf",
        "language_hint": "en",
        "doc_type_hint": "audit_report",
        "page_range": None,
    }


@pytest.fixture
def policy():
    return {
        "mode": "batch",
        "max_rung": "R3",
        "vision_token_budget": 0,
        "deadline_s": 60,
    }


@pytest.fixture
def database():
    from infra.containers.test_support import migrated_test_database

    with migrated_test_database(
        None,
        "postgresql://postgres@127.0.0.1:55445/postgres",
    ) as dsn:
        yield dsn


@pytest.fixture
def db(database):
    with psycopg.connect(database) as conn:
        yield conn
        if not conn.closed:
            conn.rollback()


@pytest.fixture
def raw_root(monkeypatch):
    from pathlib import Path
    from tempfile import TemporaryDirectory

    from railway_engine.data_root import data_root, default_marker
    marker = Path(default_marker())
    assert marker.is_file(), "Mounted data root required for runtime files"
    parent = data_root() / "fixtures/E"
    parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix="synthetic-", dir=parent) as path:
        monkeypatch.setenv("RAIL_RAW_ROOT", path)
        yield Path(path)


@pytest.fixture
def publication(db, database, parser, handoff, hints, policy, pdf_bytes, raw_root):
    from railway_engine.db.time import CanonicalWriter
    from railway_engine.documents.images import PageImages, renderer_config
    from railway_engine.documents.parse import DocumentPublisher
    from railway_engine.documents.parse.jobs import register_processors
    from railway_engine.jobs.runner import Jobs
    from railway_engine.storage import Storage

    register_processors(Jobs(database, backend="thin-ledger"))
    source = db.execute(
        "INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic E','document') RETURNING id",
        (uuid4().hex,),
    ).fetchone()[0]
    workspace = db.execute("SELECT id FROM app.workspace LIMIT 1").fetchone()[0]
    handoff["context"]["workspace_id"] = str(workspace)
    parser.handoff = copy.deepcopy(handoff)
    run = parser.run_id
    db.execute(
        "INSERT INTO ops.run(id,processor_key,workspace_id,trigger,requested_by_kind,lane,queue_key,priority,idempotency_key,payload,max_attempts) VALUES (%s,'doc.parse@1',%s,'manual','system','doc','fixture-seed',50,%s,'{}',2)",
        (run, workspace, str(uuid4())),
    )
    storage = Storage(raw_root, db)
    sha = handoff["artifact_sha256"]
    storage.put(
        BytesIO(pdf_bytes),
        {
            "source_id": str(source),
            "artifact_class": "document_original",
            "durability": "original",
            "retention_class": "original",
            "source_artifact_sha": None,
            "run_id": run,
            "media_type": "application/pdf",
        },
    )
    fetch = db.execute(
        "INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at) VALUES (%s,'fixture',%s,'{}','manual','http','new_bytes',%s,%s) RETURNING id",
        (source, handoff["source_url"], sha, handoff["captured_at"]),
    ).fetchone()[0]
    dataset = db.execute(
        "INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain) VALUES (%s,'fixture','1','Synthetic','documents') RETURNING id",
        (source,),
    ).fetchone()[0]
    edition = CanonicalWriter(db).register_edition(
        {
            "dataset_id": str(dataset),
            "edition_key": sha,
            "first_fetch_id": str(fetch),
            "captured_basis": "captured",
            "completeness": "partial",
            "scope": {},
        }
    )
    parser.storage = storage
    draft = parser.parse_structure(sha, hints, policy)
    images = PageImages(
        storage, actor_context=handoff["context"], run_id=run
    ).render_pages(sha, renderer_config())
    context = {
        "edition_id": str(edition),
        "processor_key": "doc.parse@1",
        "processor_version": "1",
        "config_digest": "a" * 64,
        "role": "primary",
        "context": handoff["context"],
    }
    tables = {
        "tables": [],
        "cells": [],
        "evidence_selectors": [],
        "checks": [],
        "counts": {"tables": 0, "cells": 0, "flags": 0},
    }

    class FixturePublisher(DocumentPublisher):
        def publish_document(self, draft, images, tables, context, **kwargs):
            from railway_engine.documents.publication.lineage import parse_inputs
            from psycopg.rows import tuple_row

            with self.connection.cursor(row_factory=tuple_row) as cur:
                parent = cur.execute(
                    "SELECT generation_manifest_sha FROM doc.document WHERE edition_id=%s AND artifact_sha=%s",
                    (context["edition_id"], draft["document_key"]),
                ).fetchone()
            kwargs.setdefault(
                "input_manifest",
                parse_inputs(
                    draft,
                    images,
                    context,
                    settings={"fixture": "E"},
                    code_path=__file__,
                ),
            )
            kwargs.setdefault(
                "family_update",
                dict(
                    families=["passages", "tables"],
                    pages=None,
                    expected_manifest_sha=parent[0] if parent else None,
                ),
            )
            return super().publish_document(draft, images, tables, context, **kwargs)

    publisher = FixturePublisher(db, storage)
    return publisher, draft, images, tables, context, storage
