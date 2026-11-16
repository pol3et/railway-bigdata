"""U2/U4–U7/U11/U17: atomic families, exact membership and page composition."""

from copy import deepcopy
from uuid import uuid4
import pytest
from psycopg import Error


def test_table_correction_does_not_replace_passages(document):
    first = document.publish("original")
    head = document.advance({k: first[k] for k in ("passages", "tables")})
    correction = document.publish("tables", pages=(2,))
    next_head = document.advance({"tables": correction["tables"]}, head)
    before, after = document.manifest(head), document.manifest(next_head)
    assert after["families"]["passages"] == before["families"]["passages"]
    assert after["families"]["tables"] != before["families"]["tables"]
    assert (
        document.manifest(after["families"]["passages"])["members"]
        == first["passages"]["members"]
    )


def test_page_two_composes_unchanged_pages(document):
    from railway_engine.documents.publication.families import compose_pages

    first = document.publish("original")
    head = document.advance({"passages": first["passages"]})
    oldsha = document.manifest(head)["families"]["passages"]
    correction = document.publish("ocr", pages=(2,))
    generation = compose_pages(
        document.db, document.manifest(oldsha), correction["passages"], [2]
    )
    newhead = document.advance({"passages": generation}, head)
    chosen = document.manifest(document.manifest(newhead)["families"]["passages"])
    assert [p["reading_id"] for p in chosen["pages"]] == [
        first["reading_id"],
        correction["reading_id"],
        first["reading_id"],
    ]
    assert {p["id"] for p in chosen["members"]} == {
        first["ids"][0],
        correction["ids"][0],
        first["ids"][2],
    }


def test_empty_family_is_explicit_and_retry_is_noop(document):
    first = document.publish("original")
    head = document.advance({"tables": first["tables"]})
    assert document.advance({"tables": first["tables"]}, head) == head
    chosen = document.manifest(document.manifest(head)["families"]["tables"])
    assert chosen["members"] == []


@pytest.mark.parametrize("fault", ["missing", "foreign", "page", "shadow"])
def test_invalid_members_never_advance(document, fault):
    first = document.publish(
        "original", role="shadow" if fault == "shadow" else "primary"
    )
    gen = deepcopy(first["passages"])
    if fault == "missing":
        gen["members"][0]["id"] = str(uuid4())
    if fault == "foreign":
        gen["document_id"] = str(uuid4())
    if fault == "page":
        gen["pages"] = gen["pages"][1:]
    with pytest.raises((Error, ValueError)), document.db.transaction():
        document.advance({"passages": gen})
    assert (
        document.db.execute(
            "SELECT generation_manifest_sha FROM doc.document WHERE id=%s",
            (document.id,),
        ).fetchone()[0]
        is None
    )


def test_stale_same_family_rejects_disjoint_recomposes(document):
    first = document.publish("original")
    base = document.advance({k: first[k] for k in ("passages", "tables")})
    second = document.publish("updated")
    a = document.advance({"tables": second["tables"]}, base)
    b = document.advance({"passages": second["passages"]}, base)
    assert (
        document.manifest(b)["families"]["tables"]
        == document.manifest(a)["families"]["tables"]
    )
    third = document.publish("conflict")
    with (
        pytest.raises((Error, ValueError), match="GENERATION_CONFLICT"),
        document.db.transaction(),
    ):
        document.advance({"passages": third["passages"]}, base)


def test_split_multipage_table_rejected(document):
    from railway_engine.documents.publication.families import compose_pages

    first = document.publish("original", table_pages=(1, 2))
    second = document.publish("replacement", pages=(2,))
    with pytest.raises(ValueError, match="multipage|split"):
        compose_pages(document.db, first["tables"], second["tables"], [2])


def test_new_passages_drop_stale_chunks_and_claims(document):
    first = document.publish("original")
    head = document.advance({"passages": first["passages"], "tables": first["tables"]})
    families = document.manifest(head)["families"]
    generation = dict(
        first["passages"],
        family="claims",
        members=[],
        depends_on={k: families[k] for k in ("passages", "tables")},
    )
    head = document.advance({"claims": generation}, head)
    assert document.manifest(head)["families"]["claims"] is not None
    second = document.publish("ocr")
    head = document.advance({"passages": second["passages"]}, head)
    assert document.manifest(head)["families"]["claims"] is None


"""U8/U11/U15: composed indexing, pinned revisions and keyword-only failure."""


class FixedEmbedder:
    model = "synthetic-fixed"
    revision = "1"
    dimension = 1024

    def encode(self, texts):
        return [[1.0] + [0.0] * 1023 for _ in texts]


class BrokenEmbedder(FixedEmbedder):
    def encode(self, texts):
        raise RuntimeError("Synthetic provider unavailable")


@pytest.mark.parametrize("broken", [False, True])
def test_index_composed_readings_and_retry(document, db, broken):
    from railway_engine.documents.publication.families import compose_pages
    from railway_engine.documents.publication.indexing import GenerationIndexer

    first = document.publish("original")
    head = document.advance({"passages": first["passages"], "tables": first["tables"]})
    correction = document.publish("ocr", pages=(2,))
    composed = compose_pages(db, first["passages"], correction["passages"], [2])
    head = document.advance({"passages": composed}, head)
    selected = document.manifest(head)["families"]
    embedder = BrokenEmbedder() if broken else FixedEmbedder()
    service = GenerationIndexer(db, document.inputs.store, embedder=embedder)
    config = dict(
        embedding_model=embedder.model,
        model_revision=embedder.revision,
        keyword_engine="builtin",
    )
    result = service.index_generation(
        document.id, selected["passages"], selected["tables"], config
    )
    assert result["chunks"] >= 2
    assert result["embeddings"] == (0 if broken else result["chunks"])
    assert bool(result["failures"]) == broken
    assert result == service.index_generation(
        document.id, selected["passages"], selected["tables"], config
    )
    rows = db.execute(
        "SELECT c.reading_id,p.reading_id FROM doc.chunk c JOIN doc.chunk_passage cp ON cp.chunk_id=c.id JOIN doc.passage p ON p.id=cp.passage_id"
    ).fetchall()
    assert rows and all(a == b for a, b in rows)
    assert len({a for a, b in rows}) == 2


def test_table_only_index_includes_anchors_without_advancing_prose(document, db):
    from railway_engine.documents.publication.indexing import GenerationIndexer
    from railway_engine.tools.evidence.snapshot import freeze, load
    from tests.engine.EP.test_snapshot import context

    first = document.publish("original")
    head = document.advance({"passages": first["passages"], "tables": first["tables"]})
    correction = document.publish("table-only", pages=(2,), table_pages=(2,))
    head = document.advance({"tables": correction["tables"]}, head)
    chosen = document.manifest(head)["families"]
    result = GenerationIndexer(
        db, document.inputs.store, embedder=FixedEmbedder()
    ).index_generation(
        document.id,
        chosen["passages"],
        chosen["tables"],
        dict(
            embedding_model=FixedEmbedder.model,
            model_revision=FixedEmbedder.revision,
            keyword_engine="builtin",
        ),
    )
    assert result["chunks"]
    selected = document.manifest(
        db.execute(
            "SELECT generation_manifest_sha FROM doc.document WHERE id=%s",
            (document.id,),
        ).fetchone()[0]
    )["families"]
    assert selected["passages"] == chosen["passages"]
    db.commit()
    from tests.engine.EP.test_snapshot import frozen

    c, m = frozen(db)
    assert set(first["ids"]) | set(correction["ids"]) <= set(
        m["representations"]["passages"]
    )


def test_real_queue_accepts_legacy_and_generation_shapes(
    document, db, database, monkeypatch
):
    import hashlib, json
    from uuid import uuid4
    from railway_engine.jobs import Jobs, JobContext
    from railway_engine.documents.search.jobs import register_processors, IndexJob
    from railway_engine.documents.search import SearchService
    from railway_engine.jobs.worker import HandlerContext

    first = document.publish("queue")
    head = document.advance({"passages": first["passages"], "tables": first["tables"]})
    chosen = document.manifest(head)["families"]
    workspace = db.execute("SELECT id FROM app.workspace LIMIT 1").fetchone()[0]
    db.commit()
    jobs = Jobs(database)
    register_processors(jobs)
    ctx = JobContext(workspace, uuid4())
    config = dict(
        embedding_model=FixedEmbedder.model,
        model_revision=FixedEmbedder.revision,
        keyword_engine="builtin",
    )
    legacy = dict(reading_id=first["reading_id"], **config)
    old = jobs.submit("doc.embed@1", legacy, "scheduled", context=ctx)
    expected = hashlib.sha256(
        json.dumps(
            [
                str(workspace),
                str(None),
                "doc.embed@1",
                f"docemb:{first['reading_id']}:{FixedEmbedder.model}@{FixedEmbedder.revision}",
            ],
            separators=(",", ":"),
        ).encode()
    ).hexdigest()
    assert (
        db.execute(
            "SELECT idempotency_key FROM ops.run WHERE id=%s", (old["run_id"],)
        ).fetchone()[0]
        == expected
    )
    assert (
        jobs.submit("doc.embed@1", legacy, "scheduled", context=ctx)["run_id"]
        == old["run_id"]
    )
    payload = dict(
        document_id=document.id,
        passages_sha=chosen["passages"],
        tables_sha=chosen["tables"],
        **config,
    )
    new = jobs.submit("doc.embed@1", payload, "scheduled", context=ctx)
    assert new["run_id"] != old["run_id"]
    assert (
        jobs.submit(
            "doc.embed@1",
            dict(reversed(list(payload.items()))),
            "scheduled",
            context=ctx,
        )["run_id"]
        == new["run_id"]
    )
    monkeypatch.setenv("RAIL_RAW_ROOT", str(document.inputs.store.root))
    for _ in range(2):
        claim = jobs.claim("EP-queue", lanes=["embed"], queue_keys=["embeddings"])
        assert claim
        result = IndexJob(
            SearchService(db, embedder=FixedEmbedder(), storage=document.inputs.store),
            writer_role=None,
        ).run(HandlerContext(jobs, claim), claim.run["payload"])
        assert result["counters"]["chunks"]
        db.commit()
