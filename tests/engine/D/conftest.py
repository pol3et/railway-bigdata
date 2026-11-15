"""Small synthetic PDFs; real storage, jobs and manifest-ordered migrations."""

import importlib
import io
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg.conninfo import make_conninfo
from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject,
    DictionaryObject,
    NameObject,
    RectangleObject,
)

ROOT = Path(__file__).resolve().parents[3]


def images_api():
    try:
        return importlib.import_module("railway_engine.documents.images")
    except ModuleNotFoundError:
        pytest.fail("lane D page image implementation is missing", pytrace=False)


@pytest.fixture
def api():
    return images_api()


@pytest.fixture(scope="session")
def pdf_bytes():
    writer = PdfWriter()
    for rotation in (0, 90, 270):
        page = writer.add_blank_page(width=240, height=360)
        page.cropbox = RectangleObject((20, 30, 220, 330))
        page.rotate(rotation)
        page[NameObject("/Resources")] = DictionaryObject(
            {
                NameObject("/Font"): DictionaryObject(
                    {
                        NameObject("/F1"): DictionaryObject(
                            {
                                NameObject("/Type"): NameObject("/Font"),
                                NameObject("/Subtype"): NameObject("/Type1"),
                                NameObject("/BaseFont"): NameObject("/Helvetica"),
                            }
                        )
                    }
                )
            }
        )
        content = DecodedStreamObject()
        content.set_data(b"BT /F1 12 Tf 45 100 Td (ALPHA BETA GAMMA) Tj ET")
        page[NameObject("/Contents")] = writer._add_object(content)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


@pytest.fixture
def database():
    import sys

    sys.path.insert(0, str(ROOT))
    from infra.containers.test_support import migrated_test_database

    with migrated_test_database(
        {"DA", "DB", "DC", "T", "S", "G", "R", "J"},
        "postgresql://postgres@127.0.0.1:55442/postgres",
    ) as url:
        yield url


@pytest.fixture
def env(database, tmp_path, pdf_bytes, api):
    from railway_engine.jobs import JobContext, Jobs
    from railway_engine.storage import Storage

    with psycopg.connect(database, autocommit=True) as db:
        source = str(
            db.execute(
                "INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic D PDF','document') RETURNING id",
                ("d-" + uuid4().hex,),
            ).fetchone()[0]
        )
        workspace = db.execute(
            "SELECT id FROM app.workspace WHERE slug='system'"
        ).fetchone()[0]
        actor = {"workspace_id": str(workspace), "user_id": None}
        marker = tmp_path / "README.md"
        marker.write_text("Synthetic drive marker; test bytes only")
        root = tmp_path / "raw"
        root.mkdir()
        store = Storage(root, db, mount_marker=marker)
        original = store.put(
            io.BytesIO(pdf_bytes),
            {
                "source_id": source,
                "artifact_class": "document_original",
                "durability": "original",
                "retention_class": "original",
                "source_artifact_sha": None,
                "run_id": None,
                "media_type": "application/pdf",
            },
        )
        doc_dsn = make_conninfo(database, user='doc_writer')
        job_dsn = make_conninfo(database, user='job_runner')
        document_db = psycopg.connect(doc_dsn, autocommit=True)
        store = Storage(root, document_db, mount_marker=marker)
        assert document_db.execute('SELECT current_user').fetchone()[0] == 'doc_writer'
        jobs = Jobs(job_dsn)
        api.register_processor(Jobs(database))  # deployment registration, before runtime roles
        context = JobContext(workspace_id=workspace, request_id=uuid4())
        request = {
            "artifact_sha": original["sha256"],
            "renderer_config": api.renderer_config(),
        }
        submitted = jobs.submit(
            "doc.page_images@1", request, "scheduled", context=context
        )
        yield {
            "db": db,
            "doc_dsn": doc_dsn,
            "store": store,
            "actor": actor,
            "original": original,
            "jobs": jobs,
            "context": context,
            "request": request,
            "run_id": submitted["run_id"],
            "service": api.PageImages(
                store, actor_context=actor, run_id=submitted["run_id"]
            ),
        }

        document_db.close()
