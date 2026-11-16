"""U5–U10/U14/U17: real PostgreSQL views, grants and lexical ranking."""

import threading
import time
from dataclasses import replace
from uuid import uuid4

import psycopg
import pytest

from railway_engine.evaluation.arms.lexical.retrieval import retrieve


def search(reader, pins, query="Railway"):
    return retrieve(
        reader, query, pins, deadline=time.monotonic() + 45, cancel=threading.Event()
    )


def test_top_five_ties_deduplicated_and_no_vectors(corpus, reader):
    pins, rows, _, _ = corpus
    assert len(rows) >= 8
    first = search(reader, pins)
    second = search(reader, pins)
    assert first == second
    assert len(first.passages) == len({p["passage_id"] for p in first.passages}) == 5
    assert len(first.chunk_ids) == len(set(first.chunk_ids))
    assert first.eligible_chunk_ids
    assert first.projection_sha256
    assert list(zip(first.scores, first.chunk_ids)) == sorted(
        zip(first.scores, first.chunk_ids), key=lambda x: (-x[0], x[1])
    )
    assert reader.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


@pytest.mark.parametrize("query", ["Kosten", "Osterreich", "arvizturo", "ABC-42"])
def test_multilingual_and_unaccented_identifier(corpus, reader, query):
    assert search(reader, corpus[0], query).passages


def test_empty_no_hit_and_stopword(corpus, reader):
    pins = corpus[0]
    assert not search(reader, pins, "unfindablezzzzz").passages
    assert not search(reader, pins, "!!!").passages
    assert not search(
        reader, replace(pins, passage_ids=(), reading_ids=(), sources={})
    ).passages


def test_missing_pin_and_changed_metadata(corpus, reader):
    pins = corpus[0]
    with pytest.raises(ValueError, match="CORPUS_MISMATCH"):
        search(reader, replace(pins, passage_ids=(*pins.passage_ids, str(uuid4()))))
    sources = {k: dict(v) for k, v in pins.sources.items()}
    sources[next(iter(sources))]["strength"] = "generated"
    with pytest.raises(ValueError, match="CORPUS_MISMATCH"):
        search(reader, replace(pins, sources=sources))


def test_partial_chunk_is_ineligible_and_window_disclosed(corpus, reader):
    pins, rows, _, _ = corpus
    # Selecting one full passage never admits a chunk with other unpinned passages.
    selected = next(p for p in rows if len(p["text"]) > 1500)
    one = replace(
        pins,
        passage_ids=(str(selected["id"]),),
        sources={
            str(selected["evidence_id"]): pins.sources[str(selected["evidence_id"])]
        },
    )
    got = search(reader, one)
    assert got.passages and len(got.passages) == 1
    assert got.passages[0]["next_offset"] == 1500
    assert len(got.passages[0]["text"]) == 1500


def test_denied_role_no_fallback(database, corpus):
    from psycopg.conninfo import make_conninfo

    with (
        psycopg.connect(
            make_conninfo(database, user="rail_catalog_reader"), autocommit=True
        ) as denied,
        pytest.raises(psycopg.errors.InsufficientPrivilege),
    ):
        search(denied, corpus[0])


def test_no_transaction_across_synthesis_and_cancel(corpus, reader):
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(TimeoutError):
        retrieve(
            reader, "Railway", corpus[0], deadline=time.monotonic() + 45, cancel=cancel
        )
    with pytest.raises(TimeoutError):
        retrieve(
            reader,
            "Railway",
            corpus[0],
            deadline=time.monotonic() + 5,
            cancel=threading.Event(),
        )
    assert reader.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


@pytest.mark.parametrize(
    "corpus", ["link_only", "metadata_only", "generated"], indirect=True
)
def test_policy_exclusions_happen_before_selection(corpus, reader):
    got = search(reader, corpus[0])
    assert not got.passages and not got.eligible_chunk_ids


def test_database_lock_deadline_rolls_back(corpus, reader, db):
    db.execute("LOCK TABLE doc.chunk IN ACCESS EXCLUSIVE MODE")
    started = time.monotonic()
    with pytest.raises(
        (TimeoutError, psycopg.errors.QueryCanceled, psycopg.errors.LockNotAvailable)
    ):
        retrieve(
            reader,
            "Railway",
            corpus[0],
            deadline=time.monotonic() + 6.15,
            cancel=threading.Event(),
        )
    assert time.monotonic() - started < 2
    assert reader.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
    db.rollback()


def test_duplicate_links_and_mixed_unpinned_chunk(corpus, reader, db):
    from uuid import uuid4

    pins, rows, _, _ = corpus
    p, q = rows[:2]
    mixed = str(uuid4())
    text = p["text"] + " " + q["text"]
    db.execute(
        """INSERT INTO doc.chunk(id,reading_id,ordinal,document_id,search_text,language,search_cfg,token_count)
        VALUES(%s,%s,900,%s,%s,'en','english',100)""",
        (mixed, p["reading_id"], p["document_id"], text),
    )
    for ordinal, item in enumerate((p, q)):
        db.execute(
            "INSERT INTO doc.chunk_passage(chunk_id,passage_id,ordinal,char_start,char_end) VALUES(%s,%s,%s,0,%s)",
            (mixed, item["id"], ordinal, len(item["text"])),
        )
    db.commit()
    got = search(reader, pins)
    assert len(got.passages) == 5 and len({x["passage_id"] for x in got.passages}) == 5
    assert mixed in got.eligible_chunk_ids
    partial = replace(
        pins, passage_ids=tuple(x for x in pins.passage_ids if x != str(q["id"]))
    )
    assert mixed not in search(reader, partial).eligible_chunk_ids
