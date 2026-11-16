import copy
import json

import psycopg
import pytest


def test_text_ready_publishes_atomically(publication, db):
    publisher, draft, images, tables, context, storage = publication
    # Host rolls back at the outer publication boundary: no visible document rows.
    with pytest.raises(RuntimeError), db.transaction():
        result = publisher.publish_document(draft, images, tables, context)
        assert result["status"] == "text_ready"
        assert db.execute("SELECT count(*) FROM doc.passage").fetchone()[0] == len(
            draft["blocks"]
        )
        raise RuntimeError("killed before commit")
    assert db.execute("SELECT count(*) FROM doc.parse_run").fetchone()[0] == 0
    result = publisher.publish_document(draft, images, tables, context)
    assert result["status"] == "text_ready"
    assert result["text_unavailable_pages"] == [3]
    assert (
        db.execute(
            "SELECT count(*) FROM doc.passage WHERE text LIKE '%123.45%'"
        ).fetchone()[0]
        == 2
    )
    assert db.execute("SELECT count(*) FROM agent_v.passages").fetchone()[0] == len(
        draft["blocks"]
    )
    with storage.open(
        result["doc_model_sha256"],
        {"purpose": "replay", "evidence_id": None, "actor_context": context["context"]},
    ) as stream:
        model = json.load(stream)
    assert (
        model["pages"][0]["images"]["view_sha256"]
        == images["pages"][0]["image_sha_view"]
    )


def test_repeated_parse_no_second_effect(publication, db):
    publisher, draft, images, tables, context, _storage = publication
    first = publisher.publish_document(draft, images, tables, context)
    before = (
        db.execute("SELECT count(*) FROM raw.evidence").fetchone()[0],
        db.execute("SELECT count(*) FROM raw.artifact").fetchone()[0],
    )
    second = publisher.publish_document(draft, images, tables, context)
    assert first == second
    assert db.execute("SELECT count(*) FROM doc.parse_run").fetchone()[0] == 1
    assert before == (
        db.execute("SELECT count(*) FROM raw.evidence").fetchone()[0],
        db.execute("SELECT count(*) FROM raw.artifact").fetchone()[0],
    )


def test_killed_publication(publication, db, database):
    publisher, draft, images, tables, context, storage = publication
    # Fixture setup survives; the publication connection is then killed mid-transaction.
    db.commit()
    publisher.publish_document(draft, images, tables, context)
    with psycopg.connect(database, autocommit=True) as observer:
        assert observer.execute("SELECT count(*) FROM doc.passage").fetchone()[0] == 0
        observer.execute("SELECT pg_terminate_backend(%s)", (db.info.backend_pid,))
    db.close()
    with psycopg.connect(database) as retry:
        from railway_engine.documents.parse import DocumentPublisher

        storage.db = retry
        result = DocumentPublisher(retry, storage).publish_document(
            draft, images, tables, context, **publication_inputs(draft, images, context)
        )
        assert result["status"] == "text_ready"
        assert retry.execute("SELECT count(*) FROM doc.parse_run").fetchone()[0] == 1
        retry.rollback()


def test_image_manifest_cannot_cross_artifacts(publication, db):
    publisher, draft, images, tables, context, _ = publication
    images["artifact_sha"] = "b" * 64
    with pytest.raises(ValueError, match="artifact"):
        publisher.publish_document(draft, images, tables, context)
    assert db.execute("SELECT count(*) FROM doc.document").fetchone()[0] == 0


def test_q_selectors_locate_multi_page_cells(publication, db):
    from railway_engine.documents.parse.publication import stable_id

    publisher, draft, images, tables, context, _storage = publication
    block = next(b for b in draft["blocks"] if "123.45" in b["text"])
    block["kind"] = "table"
    block["table_id"] = "fixture-table"
    cell = {
        "r": 0,
        "c": 0,
        "rowspan": 1,
        "colspan": 1,
        "text_raw": "123.45",
        "text_norm": "123.45",
        "is_header": False,
        "bbox": block["regions"][0]["bbox"],
        "bbox_norm": block["regions"][0]["bbox_norm"],
        "row_path": ["Project"],
        "col_path": ["Cost"],
        "value_kind": "number",
        "value_num": "123.45",
        "unit": "EUR",
        "scale": "1",
        "unit_source": "column_header",
        "symbol_raw": None,
        "missing_reason": None,
        "publisher_status": "observed",
        "locale": "en",
        "footnote_refs": [],
        "source": "text_layer",
        "strength": "text_layer_verified",
        "flags": [],
    }
    table = {
        "table_id": "fixture-table",
        "block_id": block["block_id"],
        "title": "Synthetic",
        "pages": [1, 2],
        "cells": [cell],
        "checks": [],
        "unit_source": "column_header",
    }
    draft["tables"] = [copy.deepcopy(table)]
    selector = {
        "selector_type": "table_cell",
        "document_key": draft["document_key"],
        "reading_id": draft["parse"]["parse_run_id"],
        "table_id": stable_id(draft["parse"]["parse_run_id"], "table", "fixture-table"),
        "r": 0,
        "c": 0,
        "page": 1,
        "bbox": cell["bbox"],
        "bbox_norm": cell["bbox_norm"],
        "text_raw": "123.45",
    }
    tables = {
        "tables": [table],
        "cells": [cell],
        "evidence_selectors": [selector],
        "checks": [],
        "counts": {"tables": 1, "cells": 1, "flags": 0},
    }
    result = publisher.publish_document(draft, images, tables, context)
    row = db.execute(
        "SELECT c.page_no,c.value_num,e.selector FROM doc.table_cell c JOIN raw.evidence e ON e.id=c.evidence_id"
    ).fetchone()
    assert row[0] == 1 and str(row[1]) == "123.45"
    assert row[2]["reading_id"] == result["parse_run_id"]


def test_duplicate_uses_source_evidence_across_reparse(publication, db):
    publisher, draft, images, tables, context, _ = publication
    publisher.publish_document(draft, images, tables, context)
    count = db.execute("SELECT count(*) FROM raw.evidence").fetchone()[0]
    context["config_digest"] = "b" * 64
    publisher.publish_document(draft, images, tables, context)
    assert db.execute("SELECT count(*) FROM raw.evidence").fetchone()[0] == count
    assert db.execute("SELECT count(*) FROM doc.document").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM doc.parse_run").fetchone()[0] == 2


def test_doc_type_hint_reaches_document(publication, db):
    from railway_engine.documents.parse import DocumentPublisher

    _, draft, images, tables, context, storage = publication
    publisher = DocumentPublisher(db, storage, doc_type="audit_report")
    publisher.publish_document(
        draft, images, tables, context, **publication_inputs(draft, images, context)
    )
    assert (
        db.execute("SELECT doc_type FROM doc.document").fetchone()[0] == "audit_report"
    )


def publication_inputs(draft, images, context):
    from railway_engine.documents.publication.lineage import parse_inputs

    return dict(
        input_manifest=parse_inputs(
            draft, images, context, settings={"fixture": "E"}, code_path=__file__
        ),
        family_update=dict(
            families=["passages", "tables"], pages=None, expected_manifest_sha=None
        ),
    )


@pytest.mark.parametrize("stale_text_available", [False, True])
def test_zero_text_ready_record_cannot_publish_empty_generation(
    publication, db, stale_text_available
):
    # Reproduce a4 zero-text-ready.json: failed reader, zero blocks/passages.
    publisher, draft, images, tables, context, storage = publication
    draft["blocks"] = []
    draft["tables"] = []
    draft["figures"] = []
    for page in draft["pages"]:
        page["status"] = "failed"
        page["text_available"] = stale_text_available
        page["route"]["escalations"] = ["page_reader_failed"]
    result = publisher.publish_document(draft, images, tables, context)
    assert result["status"] == "failed"
    assert "NO_READABLE_TEXT" in result["flags"]
    assert result["doc_model_sha256"] is not None
    assert db.execute("SELECT count(*) FROM doc.passage").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM doc.parse_run").fetchone()[0] == 0
    status, counters = db.execute(
        "SELECT status,counters FROM core.reading WHERE id=%s",
        (result["parse_run_id"],),
    ).fetchone()
    recovery = counters["parse_recovery"]
    assert recovery == dict(
        version=1,
        input_manifest_sha=recovery["input_manifest_sha"],
        images=images,
        doc_type="report",
    )
    pin = db.execute(
        "SELECT body FROM raw.manifest WHERE sha256=%s",
        (recovery["input_manifest_sha"],),
    ).fetchone()[0]
    assert (draft["document_key"], "data") in {
        (i["sha256"], i["role"]) for i in pin["inputs"]
    }
    assert {
        (p[k], "page_image")
        for p in images["pages"]
        for k in ("image_sha_thumb", "image_sha_view")
    } <= {(i["sha256"], i["role"]) for i in pin["inputs"]}
    assert (status, counters) == (
        "failed",
        {
            "parse_result": result,
            "reason": "NO_READABLE_TEXT",
            "parse_recovery": recovery,
        },
    )
    assert publisher.publish_document(draft, images, tables, context) == result


def test_legacy_cached_ready_is_checked_without_rewriting_history(publication, db):
    from uuid import uuid4
    from psycopg.types.json import Jsonb

    publisher, draft, images, tables, context, _ = publication
    reading = uuid4()
    # Synthetic reconstruction of the recorded old zero-text ParseResult.
    cached = dict(
        parse_run_id=str(reading),
        status="text_ready",
        doc_model_sha256=None,
        page_status=[{"page_no": 1, "status": "failed"}],
        counts={"blocks": 0, "tables": 0, "figures": 0},
        text_unavailable_pages=[1],
        instruction_like_text=0,
        cost={
            "model_calls": 0,
            "tokens_in": 0,
            "tokens_out": 0,
            "est_usd": "0",
            "seconds": 0,
            "ledger_call_ids": [],
        },
        flags=["page_reader_failed"],
    )
    db.execute(
        "INSERT INTO core.reading(id,edition_id,processor_key,processor_version,config_digest,role,status,reason,published_at,counters) VALUES (%s,%s,%s,%s,%s,'primary','published','initial',clock_timestamp(),%s)",
        (
            reading,
            context["edition_id"],
            context["processor_key"],
            context["processor_version"],
            context["config_digest"],
            Jsonb({"parse_result": cached}),
        ),
    )
    before = db.execute(
        "SELECT to_jsonb(r) FROM core.reading r WHERE id=%s", (reading,)
    ).fetchone()[0]
    result = publisher.publish_document(draft, images, tables, context)
    assert result["status"] == "failed" and "NO_READABLE_TEXT" in result["flags"]
    assert (
        db.execute(
            "SELECT to_jsonb(r) FROM core.reading r WHERE id=%s", (reading,)
        ).fetchone()[0]
        == before
    )
    assert before["counters"]["parse_result"]["status"] == "text_ready"
    assert db.execute("SELECT count(*) FROM doc.passage").fetchone()[0] == 0
