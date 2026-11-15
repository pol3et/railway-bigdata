from datetime import UTC, datetime, timedelta

import pytest
import psycopg

from railway_engine.calculations import CalculationError
from railway_engine.documents.parse.contracts import validate
from railway_engine.documents.search.service import SearchService
from railway_engine.tools.evidence.quotes import read_frozen_passage, resolve_quote
from railway_engine.tools.evidence.snapshot import freeze, load
from tests.engine.TF.fixtures import FixedEmbedder, context, next_call, publish_document


def expiry():
    return (datetime.now(UTC) + timedelta(seconds=40)).isoformat()


def test_U9_late_chunks_and_embeddings_in_existing_reading_are_excluded(db, tmp_path):
    document = publish_document(db, tmp_path)
    c = context(db)
    h = freeze(db, c, expires_at=expiry())
    sha = load(db, c, h)["evidence_manifest_sha"]
    with db.transaction():
        SearchService(db, embedder=FixedEmbedder()).index_reading(document["reading_id"], dict(
            embedding_model=FixedEmbedder.model, model_revision=FixedEmbedder.revision, keyword_engine="builtin"))
    old = SearchService.for_task(db, c, sha, embedder=FixedEmbedder()).search_passages("Railway")
    assert old["hits"] == []
    fresh = context(db, c["conversation_id"])
    new = load(db, fresh, freeze(db, fresh, expires_at=expiry()))
    assert SearchService.for_task(db, fresh, new["evidence_manifest_sha"], embedder=FixedEmbedder()).search_passages("Railway")["hits"]


def test_U9_all_families_share_one_snapshot_during_concurrent_commit(db, tmp_path):
    document = publish_document(db, tmp_path)
    c = context(db)
    committed = []
    class BarrierConnection:
        """Instrument only timing; both connections execute real production SQL."""
        info = db.info
        transaction = db.transaction
        cursor = db.cursor
        def execute(self, query, params=None):
            result = db.execute(query, params)
            if isinstance(query, str) and "agent_v.manifest_candidates" in query and params[0] == "catalogue":
                with psycopg.connect(db.info.dsn, autocommit=True) as publisher, publisher.transaction():
                    SearchService(publisher, embedder=FixedEmbedder()).index_reading(document["reading_id"], dict(
                        embedding_model=FixedEmbedder.model, model_revision=FixedEmbedder.revision, keyword_engine="builtin"))
                committed.append(True)
            return result
    h = freeze(BarrierConnection(), c, expires_at=expiry())
    assert committed == [True]
    assert db.execute("SELECT count(*) FROM doc.chunk").fetchone()[0] > 0
    assert load(db, c, h)["representations"]["chunks"] == []


def test_U23_U24_real_frozen_read_and_quote(db, tmp_path):
    doc = publish_document(db, tmp_path)
    c = context(db)
    h = freeze(db, c, expires_at=expiry())
    c = next_call(db, c, "docs_read", 2)
    read = read_frozen_passage(db, c, h, doc["passage_id"])
    validate("document-read", read["window"])
    selector = read["window"]["locator"]["selector"]
    assert selector["selector_type"] == "text_span"
    assert selector["char_start"] == 0 and selector["char_end"] == len(doc["text"])
    start = doc["text"].index("Cafe")
    result = resolve_quote(db, c, h, doc["passage_id"], start, start + 5, read_handles=[read["handle"]])
    assert result["text"] == "Cafe\u0301"
    assert result["offset_unit"] == "unicode_code_point"
    with pytest.raises(CalculationError):
        resolve_quote(db, c, h, doc["passage_id"], start, start + 5, read_handles=[])
