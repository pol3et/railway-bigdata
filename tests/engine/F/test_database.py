import copy
from uuid import uuid4

import psycopg
import pytest


def test_keyword_engine_declared(indexed):
    service, _, result = indexed
    assert result["keyword_engine"] == "builtin"
    answer = service.search_passages("railway cost")
    assert answer["hits"]
    assert answer["keyword_engine"] == "builtin"
    assert all(h["keyword_engine"] == "builtin" for h in answer["hits"])


def test_model_revision_isolation(indexed, db, embedder, config):
    service, reading, _ = indexed
    old = service.retrieval_lists("railway")
    assert old["vector"]
    embedder.revision = "b" * 40
    assert service.retrieval_lists("railway")["vector"] == []
    updated = dict(config, model_revision=embedder.revision)
    service.index_reading(reading, updated)
    db.commit()
    assert service.retrieval_lists("railway")["vector"] == old["vector"]
    assert (
        db.execute(
            "SELECT count(DISTINCT model_revision) FROM doc.chunk_embedding"
        ).fetchone()[0]
        == 2
    )


def test_required_passage_rank_fixture(published, db, real_embedder, config):
    from railway_engine.documents.parse.contracts import validate
    from railway_engine.documents.search import SearchService

    service = SearchService(db, embedder=real_embedder)
    service.index_reading(published[0]["parse_run_id"], config)
    lists = service.retrieval_lists("project cost")
    assert all(lists[k] for k in ("keyword", "vector", "merged"))
    answer = service.search_passages("project cost")
    validate("document-read", answer, "SearchResult")
    required = next(h for h in answer["hits"] if "123.45" in h["snippet"])
    for leg in ("keyword", "vector", "merged"):
        assert required["passage_id"] in service.passage_ids(lists[leg][:10])
    read = service.read_passage(required["passage_id"], 0, 1500)
    validate("document-read", read)
    assert "123.45 EUR" in read["text"]
    assert read["evidence_id"] == required["evidence_id"]
    assert read["locator"]["boxes_norm"]


def test_repeated_index_no_second_effect(indexed, db, config):
    service, reading, original = indexed
    before = db.execute("SELECT count(*) FROM doc.chunk_embedding").fetchone()[0]
    second = service.index_reading(reading, config)
    assert second == original
    assert (
        db.execute("SELECT count(*) FROM doc.chunk_embedding").fetchone()[0] == before
    )


def test_killed_publication(published, db, database, embedder, config):
    from railway_engine.documents.search import SearchService

    reading = published[0]["parse_run_id"]
    victim = psycopg.connect(database)
    pid = victim.info.backend_pid
    SearchService(victim, embedder=embedder).index_reading(reading, config)
    db.execute("SELECT pg_terminate_backend(%s)", (pid,))
    db.commit()
    victim.close()
    assert db.execute("SELECT count(*) FROM doc.chunk").fetchone()[0] == 0
    result = SearchService(db, embedder=embedder).index_reading(reading, config)
    assert result["chunks"] > 0


def test_embedding_failure_keeps_keyword_and_retries(published, db, embedder, config):
    from railway_engine.documents.search import SearchService

    class Broken(type(embedder)):
        def encode(self, texts):
            raise RuntimeError("source text must not reach logs")

    service = SearchService(db, embedder=Broken())
    reading = published[0]["parse_run_id"]
    result = service.index_reading(reading, config)
    assert result["chunks"] > 0 and result["embeddings"] == 0 and result["failures"]
    assert "source text" not in str(result)
    assert service.retrieval_lists("project cost")["keyword"]
    service.embedder = embedder
    assert service.index_reading(reading, config)["embeddings"] == result["chunks"]


def test_filters_and_deferred_arguments(indexed):
    service, _, _ = indexed
    result = service.search_passages("railway", language="en")
    document = result["hits"][0]["document_id"]
    assert service.search_passages("railway", document_id=document)["hits"]
    assert not service.search_passages("railway", document_id=str(uuid4()))["hits"]
    assert not service.search_passages("railway", project_id=str(uuid4()))["hits"]
    assert not service.search_passages("railway", language="hu")["hits"]
    assert not service.search_passages("railway", date_from="2100-01-01")["hits"]
    for options in ({"as_of": "2026-01-01"}, {"cursor": "unknown"}, {"limit": 21}):
        with pytest.raises(ValueError):
            service.search_passages("railway", **options)


def test_shadow_and_superseded_readings_excluded(publication, db, embedder, config):
    from railway_engine.documents.search import SearchService

    publisher, draft, images, tables, context, _ = publication
    service = SearchService(db, embedder=embedder)
    shadow = publisher.publish_document(
        draft, images, tables, dict(context, role="shadow")
    )
    service.index_reading(shadow["parse_run_id"], config)
    assert service.search_passages("railway")["hits"] == []
    original = publisher.publish_document(draft, images, tables, context)
    service.index_reading(original["parse_run_id"], config)
    ids = {h["passage_id"] for h in service.search_passages("railway")["hits"]}
    assert ids
    latest = publisher.publish_document(
        copy.deepcopy(draft), images, tables, dict(context, config_digest="b" * 64)
    )
    service.index_reading(latest["parse_run_id"], config)
    assert not ids.intersection(
        h["passage_id"] for h in service.search_passages("railway")["hits"]
    )


def test_revision_specific_indexes(indexed, db, embedder):
    from railway_engine.documents.search.indexes import install_indexes

    install_indexes(db, embedder.model, embedder.revision)
    install_indexes(db, embedder.model, embedder.revision)
    indexes = db.execute(
        "SELECT indexdef FROM pg_indexes WHERE schemaname='doc' AND indexname LIKE 'f_%'"
    ).fetchall()
    assert len(indexes) == 5
    assert any(
        "hnsw" in x[0] and embedder.revision in x[0] and "1024" in x[0] for x in indexes
    )
    assert any("text_unaccented" in x[0] for x in indexes)


def test_real_readonly_and_writer_roles(published, db, database, embedder, config):
    from psycopg.conninfo import make_conninfo

    from railway_engine.documents.search import SearchService

    # Deployment prerequisite missing from S at 8ed8cca, reproduced in
    # jobs-green.txt. No production grant/migration is changed by F. This
    # narrow fixture grant exercises the actual reader with the capability
    # the integrator must provision; it grants no writes or helper execution.
    db.execute("GRANT USAGE ON SCHEMA public TO admin_ro")
    db.commit()

    with (
        psycopg.connect(
            make_conninfo(database, user="admin_ro"), autocommit=True
        ) as reader,
        psycopg.connect(make_conninfo(database, user="doc_writer")) as writer,
        psycopg.connect(
            make_conninfo(database, user="rail_document_reader"), autocommit=True
        ) as evidence,
    ):
        service = SearchService(reader, embedder=embedder, evidence_connection=evidence)
        result = service.index_reading(
            published[0]["parse_run_id"], config, connection=writer
        )
        writer.commit()
        assert result["chunks"]
        answer = service.search_passages("railway cost")
        assert answer["hits"]
        assert service.read_passage(answer["hits"][0]["passage_id"])["text"]
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            reader.execute("DELETE FROM doc.chunk")
