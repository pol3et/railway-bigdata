"""U5–U10/U14/U17: real PostgreSQL views, grants and lexical ranking."""

import json
import threading
import time
from dataclasses import replace
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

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


def test_scoped_reads_are_bounded_and_preserve_the_full_projection(corpus, reader, monkeypatch):
    from railway_engine.evaluation.arms.lexical import retrieval

    pins = corpus[0]
    expected = search(reader, pins)
    batches = []

    class ObservedCursor(psycopg.Cursor):
        def execute(self, query, params=None, **kwargs):
            if 'agent_v.passage_evidence' in str(query):
                batches.append(tuple(params[4]))
                # Every batch authenticates the same full, admitted corpus.
                assert params[3] == pins.scope.corpus_json
                assert params[2].obj == json.loads(pins.scope.context_json)
            return super().execute(query, params, **kwargs)

    monkeypatch.setattr(retrieval, 'PASSAGE_BATCH_SIZE', 3, raising=False)
    monkeypatch.setattr(reader, 'cursor_factory', ObservedCursor)
    assert search(reader, pins) == expected
    assert max(map(len, batches)) <= 3
    assert [ident for batch in batches for ident in batch] == list(pins.passage_ids)
    assert reader.info.transaction_status == psycopg.pq.TransactionStatus.IDLE
    # A missing pin after the first batch must still reject the entire read.
    with pytest.raises(ValueError, match='CORPUS_MISMATCH: missing passage'):
        search(reader, replace(pins, passage_ids=(*pins.passage_ids, str(uuid4()))))
    assert reader.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


def test_empty_read_still_authenticates_the_admitted_scope(corpus, reader):
    from railway_engine.evaluation.arms.lexical.types import EvaluationScope
    from railway_engine.review import canonical

    pins = corpus[0]
    context = json.loads(pins.scope.context_json)
    context.update(origin='control', agent_run_id=None, task_id=None, turn_id=None)
    empty = replace(pins, passage_ids=(), reading_ids=(), sources={},
        scope=EvaluationScope(canonical(context), pins.scope.corpus_json))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        search(reader, empty)
    assert reader.info.transaction_status == psycopg.pq.TransactionStatus.IDLE


def test_document_retrieval_does_not_enumerate_canonical_records(corpus,reader,db):
    # The retained corpus has many unrelated canonical records. A document-only
    # lookup must not evaluate that stream to prove passage evidence visibility.
    definition,body=db.execute("SELECT pg_get_functiondef(oid),prosrc FROM pg_proc WHERE pronamespace='core'::regnamespace AND proname='records_at'").fetchone()
    # Preserve the signature, ownership and grants while making unrelated work
    # observable. This isolated test database is discarded by its fixture.
    replacement=definition.replace(body," BEGIN RAISE EXCEPTION 'unrelated canonical record scan'; END ").replace('LANGUAGE sql','LANGUAGE plpgsql')
    assert replacement!=definition
    db.execute(replacement,prepare=False)
    db.commit()
    assert search(reader,corpus[0]).passages


def test_passage_evidence_preserves_visibility_metadata_and_grants(corpus,reader,db):
    ids=list(corpus[0].passage_ids)
    scope=corpus[0].scope
    args=(Jsonb(json.loads(scope.context_json)),scope.corpus_json)
    broad=reader.execute("SELECT id,selector,retention,display,strength FROM agent_v.evidence WHERE id=ANY(%s::uuid[]) ORDER BY id",(list(corpus[0].sources),)).fetchall()
    narrow=reader.execute("SELECT * FROM agent_v.passage_evidence(%s,%s,%s::uuid[]) ORDER BY id",(*args,ids,)).fetchall()
    assert narrow==broad and narrow
    assert reader.execute("SELECT * FROM agent_v.passage_evidence(%s,%s,%s::uuid[]) ORDER BY id",(*args,ids+ids,)).fetchall()==broad
    assert reader.execute('SELECT * FROM agent_v.passage_evidence(%s,%s,%s::uuid[])',(*args,[str(uuid4())],)).fetchall()==[]
    assert reader.execute('SELECT * FROM agent_v.passage_evidence(%s,%s,%s::uuid[])',(*args,[str(narrow[0][0])],)).fetchall()==[]
    assert not db.execute("SELECT has_table_privilege('rail_document_reader','raw.evidence','SELECT')").fetchone()[0]
    assert not db.execute("SELECT has_function_privilege('rail_agent_writer','agent_v.passage_evidence(jsonb,text,uuid[])','EXECUTE')").fetchone()[0]


def test_passage_evidence_retains_unverified_numeric_strength_downgrade(corpus,reader,db):
    original_id=next(iter(corpus[0].sources))
    evidence_id,passage_id=str(uuid4()),str(uuid4())
    # Append a synthetic cell-backed passage. Published evidence is immutable.
    db.execute("""INSERT INTO raw.evidence SELECT (jsonb_populate_record(NULL::raw.evidence,
        to_jsonb(e)||jsonb_build_object('id',%s::text,'selector_type','table_cell','strength','native_verified',
        'selector',e.selector||'{"synthetic_numeric_test":true}'::jsonb,
        'selector_digest',review.digest(e.selector||'{"synthetic_numeric_test":true}'::jsonb)))).*
        FROM raw.evidence e WHERE e.id=%s""",(evidence_id,original_id))
    db.execute("""INSERT INTO doc.passage SELECT (jsonb_populate_record(NULL::doc.passage,
        to_jsonb(p)||jsonb_build_object('id',%s::text,'evidence_id',%s::text,
        'ordinal',(SELECT max(ordinal)+1 FROM doc.passage WHERE reading_id=p.reading_id)))).*
        FROM doc.passage p WHERE p.evidence_id=%s LIMIT 1""",(passage_id,evidence_id,original_id))
    from copy import deepcopy
    from railway_engine.documents.publication.families import FamilyPublisher
    publisher=FamilyPublisher(db,corpus[2].storage)
    document_id,head=db.execute("SELECT p.document_id,d.generation_manifest_sha FROM doc.passage p JOIN doc.document d ON d.id=p.document_id WHERE p.id=%s",(passage_id,)).fetchone()
    generation=deepcopy(publisher.load(publisher.load(head)['families']['passages']))
    generation['members'].append(dict(kind='passage',id=passage_id))
    publisher.publish(document_id,{'passages':generation},expected_manifest_sha=head)
    db.commit()
    broad=reader.execute('SELECT strength FROM agent_v.evidence WHERE id=%s',(evidence_id,)).fetchone()
    from .test_scope import register_scope
    context,corpus_json=register_scope(db,[passage_id])
    narrow=reader.execute('SELECT strength FROM agent_v.passage_evidence(%s,%s,%s::uuid[]) WHERE id=%s',
                          (Jsonb(context),corpus_json,[passage_id],evidence_id)).fetchone()
    assert broad==narrow==('text_layer_unchecked',)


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

    pins, rows, indexer, _ = corpus
    p, q = rows[:2]
    mixed = str(uuid4())
    text = p["text"] + " " + q["text"]
    # The manually constructed chunk must belong to an explicitly selected
    # generation; merely inserting an unselected row no longer publishes it.
    from io import BytesIO
    from copy import deepcopy
    from railway_engine.documents.publication.families import FamilyPublisher
    from railway_engine.documents.publication.lineage import input_manifest, input_entry
    from railway_engine.storage.manifests import canonical_bytes

    publisher = FamilyPublisher(db, indexer.storage)
    head, source = db.execute(
        "SELECT d.generation_manifest_sha,ds.source_id FROM doc.document d JOIN core.edition e ON e.id=d.edition_id JOIN core.dataset ds ON ds.id=e.dataset_id WHERE d.id=%s",
        (p["document_id"],),
    ).fetchone()
    prior = publisher.load(publisher.load(head)["families"]["chunks_embeddings"])
    blob = indexer.storage.put(
        BytesIO(
            canonical_bytes(
                dict(chunk_id=mixed, text=text, passages=[str(p["id"]), str(q["id"])])
            )
        ),
        dict(
            source_id=str(source),
            run_id=None,
            artifact_class="upload",
            durability="original",
            retention_class="original",
            media_type="application/json",
        ),
    )["sha256"]
    pin = publisher.manifests.put(
        "input_manifest",
        input_manifest(
            [input_entry(blob, "attachment", "sha256:" + blob)],
            processor_key="doc.embed@1",
            processor_version="1",
            code_path=__file__,
            settings={"fixture": "BL mixed chunk"},
            pages=[],
            models=[],
            parents=[prior["input_manifest_sha"]],
        ),
        source_id=source,
        run_id=None,
    )
    generation = deepcopy(prior)
    generation["input_manifest_sha"] = pin
    generation["members"].append(dict(kind="chunk", id=mixed))
    own = publisher.manifests.put(
        "document_generation", generation, source_id=source, run_id=None
    )
    db.execute(
        """INSERT INTO doc.chunk(id,reading_id,ordinal,document_id,search_text,language,search_cfg,token_count,generation_sha)
        VALUES(%s,%s,900,%s,%s,'en','english',100,%s)""",
        (mixed, p["reading_id"], p["document_id"], text, own),
    )
    for ordinal, item in enumerate((p, q)):
        db.execute(
            "INSERT INTO doc.chunk_passage(chunk_id,passage_id,ordinal,char_start,char_end) VALUES(%s,%s,%s,0,%s)",
            (mixed, item["id"], ordinal, len(item["text"])),
        )
    publisher.publish(
        p["document_id"], {"chunks_embeddings": generation}, expected_manifest_sha=head
    )
    db.commit()
    got = search(reader, pins)
    assert len(got.passages) == 5 and len({x["passage_id"] for x in got.passages}) == 5
    assert mixed in got.eligible_chunk_ids
    partial = replace(
        pins, passage_ids=tuple(x for x in pins.passage_ids if x != str(q["id"]))
    )
    assert mixed not in search(reader, partial).eligible_chunk_ids
