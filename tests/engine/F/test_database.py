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


def test_removed_source_not_served(indexed, publication):
    from railway_engine.documents.search import SearchError

    service, _, _ = indexed
    first = service.search_passages("railway")["hits"][0]
    _, _, _, _, context, storage = publication
    removed = storage.cleanup(
        {
            "retention_class": "original",
            "dry_run": False,
            "force": True,
            "reason": "Synthetic F removal regression",
            "actor_context": context["context"],
        }
    )
    # K14 supersedes forced deletion of required inputs. Exercise an external
    # loss separately; the read policy must still refuse unavailable originals.
    assert not removed["removed"] and not removed["failures"]
    assert (
        storage.scalar("SELECT artifact_sha FROM doc.document LIMIT 1")
        in removed["protected"]
    )
    for sha in removed["protected"]:
        (storage.root / storage.key(sha)).unlink()
        storage._audit(
            sha,
            "storage.cleanup",
            context["context"],
            {"dry_run": False, "fixture_external_loss": True},
            {"state": "removed"},
            "Synthetic external file loss",
        )
    with pytest.raises(SearchError, match="DOCUMENT_NOT_STORED"):
        service.read_passage(first["passage_id"])
    assert not service.search_passages("railway")["hits"]


def test_autocommit_publication_requires_transaction(
    published, database, embedder, config
):
    from railway_engine.documents.search import SearchService

    with psycopg.connect(database, autocommit=True) as connection:
        service = SearchService(connection, embedder=embedder)
        with pytest.raises(ValueError, match="transaction"):
            service.index_reading(published[0]["parse_run_id"], config)
        assert connection.execute("SELECT count(*) FROM doc.chunk").fetchone()[0] == 0
        with connection.transaction():
            assert service.index_reading(published[0]["parse_run_id"], config)["chunks"]


def test_concurrent_index_one_effect(published, database, embedder, config):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    from railway_engine.documents.search import SearchService

    barrier = Barrier(2)

    def run():
        with psycopg.connect(database) as connection:
            service = SearchService(connection, embedder=embedder)
            prepared = service.prepare_index(published[0]["parse_run_id"], config)
            barrier.wait(timeout=10)
            return service.publish_index(prepared)

    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = list(pool.map(lambda _: run(), range(2)))
    assert a == b and a["chunks"]
    with psycopg.connect(database) as connection:
        assert (
            connection.execute("SELECT count(*) FROM doc.chunk").fetchone()[0]
            == a["chunks"]
        )


def test_ambiguous_document_types_are_explicit(indexed):
    from railway_engine.documents.search import SearchError

    service, _, _ = indexed
    for kind in ("annual_report", "plan", "announcement"):
        with pytest.raises(SearchError, match="DOCUMENT_TYPE_UNAVAILABLE"):
            service.search_passages("railway", doc_type=kind)


def test_project_requires_accepted_about_link(indexed, published, db, publication):
    from psycopg.types.json import Jsonb

    from railway_engine.db.time import CanonicalWriter

    service, _reading, _ = indexed
    hit = service.search_passages("project cost")["hits"][0]
    project, claim, assertion = [str(uuid4()) for _ in range(3)]
    writer = CanonicalWriter(db)
    from railway_engine.documents.publication.lineage import register_capture_inputs

    storage = publication[-1]
    source, sha = db.execute(
        "SELECT a.source_id,a.sha256 FROM raw.artifact a JOIN doc.document d ON d.artifact_sha=a.sha256 LIMIT 1"
    ).fetchone()
    input_sha = register_capture_inputs(
        db,
        storage,
        source_id=source,
        sha=sha,
        processor_key="doc.parse_on_request@1",
        processor_version="test-facts",
        settings={"fixture": "F-project-about"},
        code_path=__file__,
    )
    fact_reading = writer.start_reading(
        published[2]["edition_id"],
        "doc.parse_on_request@1",
        "test-facts",
        "c" * 64,
        role="primary",
    )

    def record(rid, kind, data):
        return {
            "id": rid,
            "kind": kind,
            "lineage_key": rid,
            "evidence_id": hit["evidence_id"],
            "data": data,
        }

    # N owns real claim publication. This synthetic T publication uses the
    # registered alternate parse key to keep the document reading current.
    writer.publish_reading(
        fact_reading,
        {
            "input_manifest_sha": input_sha,
            "records": [
                record(project, "entity", {"entity_type": "project"}),
                record(
                    claim,
                    "claim",
                    {
                        "passage_id": hit["passage_id"],
                        "modality": "assertion",
                        "polarity": "neutral",
                        "quote_exact": hit["snippet"],
                        "quote_verified": True,
                    },
                ),
                record(
                    assertion,
                    "assertion",
                    {
                        "subject_id": claim,
                        "object_id": project,
                        "predicate": "about",
                        "basis": "inferred",
                        "method": "synthetic F fixture",
                    },
                ),
            ],
        },
    )
    assert not service.search_passages("project cost", project_id=project)["hits"]
    item = db.execute(
        "INSERT INTO review.item(kind,subject_record_id,payload,payload_sha256,origin) VALUES ('match.passage_about_project',%s,%s,%s,'owner') RETURNING id",
        (assertion, Jsonb({"kind": "pairs", "data": {}}), "d" * 64),
    ).fetchone()[0]
    decision = db.execute(
        "INSERT INTO review.decision(item_id,basis,label,decided_by_user_id) VALUES (%s,'human','about',(SELECT id FROM app.user_account WHERE platform_role='admin' LIMIT 1)) RETURNING id",
        (item,),
    ).fetchone()[0]
    assert service.search_passages("project cost", project_id=project)["hits"]
    db.execute(
        "INSERT INTO review.decision(item_id,basis,label,decided_by_user_id,reverses_decision_id) VALUES (%s,'reversal','not_about',(SELECT id FROM app.user_account WHERE platform_role='admin' LIMIT 1),%s)",
        (item, decision),
    )
    assert not service.search_passages("project cost", project_id=project)["hits"]
