"""Three-page immutable representations, registered synthetic inputs, real SQL."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

import hashlib
from uuid import uuid4
import pytest
from psycopg.types.json import Jsonb
from tests.engine.EI.conftest import db, store, inputs
from infra.containers.test_support import migrated_test_database


@pytest.fixture
def database():
    with migrated_test_database(
        None, "postgresql://postgres@127.0.0.1:55430/postgres"
    ) as url:
        yield url


class Document:
    def __init__(self, inputs):
        self.inputs = inputs
        self.db = inputs.db
        self.id = str(uuid4())
        self.exists = False

    def publish(
        self,
        version,
        *,
        pages=(1, 2, 3),
        role="primary",
        table_pages=None,
        numeric_strength=None,
        lines=None,
        line_languages=None,
        display="full",
    ):
        value = self.inputs.body(version=version)
        value["recipe"]["pages"] = list(pages)
        sha = self.inputs.register(value)
        from railway_engine.documents.publication.lineage import config_digest

        reading = str(
            self.db.execute(
                "SELECT core.start_reading(%s,%s,%s,%s,%s)",
                (
                    self.inputs.edition,
                    self.inputs.processor,
                    "1",
                    config_digest("0" * 64, sha),
                    role,
                ),
            ).fetchone()[0]
        )
        passages = []
        evidence = []
        source_lines = lines if lines is not None else [(page, None) for page in pages]
        for i, (page, text) in enumerate(source_lines):
            pid, eid = str(uuid4()), str(uuid4())
            if text is None:
                text = f"Synthetic page {page}: railway 🚆 cafe\u0301 {version}"
            selector = dict(
                selector_type="pdf_region",
                page=page,
                bbox=[0, 0, 100, 50],
                bbox_norm=[0, 0, 0.5, 0.25],
            )
            selector_sha = hashlib.sha256((eid + text).encode()).hexdigest()
            evidence.append(
                dict(
                    id=eid,
                    artifact_sha=self.inputs.data,
                    selector_type="pdf_region",
                    selector=selector,
                    selector_digest=selector_sha,
                    retention="original_bytes",
                    display=display,
                    strength="text_layer_unchecked",
                )
            )
            passages.append(
                dict(
                    id=pid,
                    document_id=self.id,
                    ordinal=i,
                    kind="paragraph",
                    text=text,
                    page_no=page,
                    bbox=[0, 0, 100, 50],
                    bbox_norm=[0, 0, 0.5, 0.25],
                    strength="text_layer_unchecked",
                    evidence_id=eid,
                    language=line_languages[i] if line_languages else "en",
                    display=display,
                )
            )
        tables = []
        if table_pages:
            tables = [
                dict(
                    id=str(uuid4()),
                    document_id=self.id,
                    table_key="synthetic",
                    passage_id=passages[0]["id"],
                    pages=list(table_pages),
                )
            ]
        cells = []
        if numeric_strength:
            tables[0]["checks"] = {
                "items": [{"code": "numeric_quality_v1", "status": "pass"}]
            }
            for col, (number, flags) in enumerate(
                (("12.5", ["unit_unknown"]), ("22.5", []))
            ):
                eid = str(uuid4())
                evidence.append(
                    dict(
                        id=eid,
                        artifact_sha=self.inputs.data,
                        selector_type="table_cell",
                        selector={"table_id": tables[0]["id"], "r": 0, "c": col},
                        selector_digest=hashlib.sha256(eid.encode()).hexdigest(),
                        retention="original_bytes",
                        display=display,
                        strength=numeric_strength,
                    )
                )
                cells.append(
                    dict(
                        table_id=tables[0]["id"],
                        r=0,
                        c=col,
                        text_raw=number,
                        value_num=number,
                        value_status="observed",
                        page_no=pages[0],
                        strength=numeric_strength,
                        flags=flags,
                        evidence_id=eid,
                    )
                )
        rows = dict(
            table_cells=cells,
            input_manifest_sha=sha,
            documents=[]
            if self.exists
            else [
                dict(
                    id=self.id,
                    edition_id=str(self.inputs.edition),
                    artifact_sha=self.inputs.data,
                    doc_type="audit_report",
                    display=display,
                )
            ],
            parse_runs=[dict(pipeline_version="fixture/1", status="published")],
            pages=[
                dict(
                    page_no=p,
                    width_pt="200",
                    height_pt="200",
                    status="accepted",
                    text_available=True,
                )
                for p in pages
            ],
            passages=passages,
            tables=tables,
            evidence=evidence,
        )
        self.db.execute("SELECT core.publish_reading(%s,%s)", (reading, Jsonb(rows)))
        self.exists = True

        def gen(family, members):
            return dict(
                version=1,
                document_id=self.id,
                family=family,
                input_manifest_sha=sha,
                pages=[dict(page_no=p, reading_id=reading) for p in pages],
                members=members,
                embedding_keys=[],
                depends_on=dict(passages=None, tables=None),
            )

        return dict(
            reading_id=reading,
            passages=gen(
                "passages", [dict(kind="passage", id=p["id"]) for p in passages]
            ),
            tables=gen("tables", [dict(kind="table", id=t["id"]) for t in tables]),
            numeric_cells=cells,
            table_id=tables[0]["id"] if tables else None,
            text=[p["text"] for p in passages],
            ids=[p["id"] for p in passages],
        )

    def advance(self, updates, expected=None):
        from railway_engine.documents.publication.families import FamilyPublisher

        return FamilyPublisher(self.db, self.inputs.store).publish(
            self.id, updates, expected_manifest_sha=expected
        )

    def manifest(self, sha):
        return self.db.execute(
            "SELECT body FROM raw.manifest WHERE sha256=%s", (sha,)
        ).fetchone()[0]


@pytest.fixture
def document(inputs):
    return Document(inputs)


# Reuse E's synthetic PDF/reader, with this lane's database and raw root.
import runpy
from pathlib import Path

_e = runpy.run_path(
    str(Path(__file__).resolve().parents[3] / "tests/engine/E/conftest.py")
)
for _name in ("pdf_bytes", "handoff", "parser", "hints", "policy", "publication"):
    globals()[_name] = _e[_name]


@pytest.fixture
def raw_root(store):
    return store.root
