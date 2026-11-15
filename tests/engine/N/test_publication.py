"""Actual publication/rollback/lease tests; synthetic WARC and recorded model wire."""

from io import BytesIO
from uuid import uuid4

import psycopg
import pytest

from .test_checks import extraction
from .test_html import URL, warc_bytes


def publish_html(harness):
    from railway_engine.db.time import CanonicalWriter
    from railway_engine.documents.news.publication import NewsPublisher

    data = warc_bytes()
    artifact = harness["storage"].put(
        BytesIO(data),
        {
            "source_id": harness["source"],
            "artifact_class": "warc",
            "durability": "original",
            "retention_class": "original",
            "run_id": harness["run_id"],
            "media_type": "application/warc",
        },
    )
    db = harness["db"]
    fetch = db.execute(
        "INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at) VALUES (%s,%s,%s,'{}','manual','http','new_bytes',%s,'2026-01-01') RETURNING id",
        (harness["source"], uuid4().hex, URL, artifact["sha256"]),
    ).fetchone()[0]
    writer = CanonicalWriter(db)
    dataset = writer.create_dataset(
        {
            "source_id": harness["source"],
            "publisher_code": "synthetic",
            "release_lineage": "1",
            "title": "Synthetic news",
            "domain": "documents",
        }
    )
    edition = writer.register_edition(
        {
            "dataset_id": str(dataset),
            "edition_key": artifact["sha256"],
            "first_fetch_id": str(fetch),
            "captured_basis": "captured",
            "completeness": "partial",
            "scope": {},
        }
    )
    handoff = {
        "artifact_sha256": artifact["sha256"],
        "media_type": "application/warc",
        "source_url": URL,
        "captured_at": "2026-01-01T00:00:00Z",
        "language_hint": "de",
        "doc_type_hint": "news_article",
        "retention": "original_bytes",
        "display": "excerpt",
        "rights_case": "R3",
        "priority_class": "scheduled",
        "trigger": "batch",
        "pages": None,
        "conversation_id": None,
        "turn_id": None,
        "context": {
            "workspace_id": harness["workspace"],
            "request_id": str(uuid4()),
            "user_id": None,
            "conversation_id": None,
            "agent_run_id": None,
            "turn_id": None,
            "root_run_id": None,
        },
    }
    publisher = NewsPublisher(db, harness["storage"])
    with db.transaction():
        result = publisher.publish(handoff, str(edition), harness["run_id"])
    return result, handoff, str(edition)


def request(harness, published, ordinal=1):
    from railway_engine.documents.news.service import claim_payload

    return claim_payload(
        harness["db"],
        harness["storage"],
        published["parse_run_id"],
        [published["passage_ids"][ordinal]],
        model="synthetic",
        prompt_version="N-test/1",
        actor_context={"workspace_id": harness["workspace"]},
    )


def run_claim(harness, payload, reply):
    from railway_engine.documents.news.extractor import ClaimExtractor
    from railway_engine.documents.news.publication import ClaimPublisher
    from railway_engine.documents.news.service import ClaimService
    from railway_engine.jobs.worker import HandlerContext
    from railway_engine.storage import Storage

    harness["replies"].append({"extractions": [reply]})
    jobs = harness["jobs"]
    queued = jobs.submit(
        "doc.claim_extract@1", payload, "scheduled", context=harness["context"]
    )
    claim = jobs.claim(
        "N-test", lanes=["model"], queue_keys=["batch.doc.claim_extract"]
    )
    assert claim is not None
    service = ClaimService(
        harness["db"],
        harness["storage"],
        ClaimExtractor(harness["gateway"], prompt_version="N-test/1"),
        lambda conn: ClaimPublisher(conn, Storage(harness["storage"].root, conn)),
        writer_role=None,
    )
    return service.run(HandlerContext(jobs, claim), payload), queued


def test_html_publication_and_f19(harness):
    from railway_engine.documents.news.publication import NewsPublisher
    from railway_engine.documents.parse.contracts import validate

    result, handoff, edition = publish_html(harness)
    again = NewsPublisher(harness["db"], harness["storage"]).publish(
        handoff, edition, harness["run_id"]
    )
    assert result == again
    db = harness["db"]
    assert db.execute(
        "SELECT retention,display,rights_case FROM doc.document"
    ).fetchone() == ("original_bytes", "excerpt", "keep_full_show_excerpt_link")
    assert db.execute("SELECT count(*) FROM doc.page").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM doc.doc_table").fetchone()[0] == 1
    with harness["storage"].open(
        result["doc_model_sha256"],
        {"purpose": "test", "actor_context": {"workspace_id": harness["workspace"]}},
    ) as f:
        import json

        model = json.load(f)
    validate("doc-model", model)
    assert model["tables"][0]["cells"][3]["text_raw"] == "1,2 Millionen"
    assert db.execute("SELECT count(*) FROM doc.passage").fetchone()[0] == len(
        result["passage_ids"]
    )


def test_duplicate_effect(harness):

    published, _, _ = publish_html(harness)
    payload = request(harness, published)
    result, queued = run_claim(
        harness, payload, extraction("Die Strecke soll im Dezember 2025 öffnen.")
    )
    duplicate = harness["jobs"].submit(
        "doc.claim_extract@1", payload, "scheduled", context=harness["context"]
    )
    assert duplicate["duplicate_of"] == queued["run_id"]
    assert len(harness["calls"]) == 1
    db = harness["db"]
    assert db.execute("SELECT count(*) FROM fact.claim").fetchone()[0] == 1
    assert (
        db.execute("SELECT known_from FROM core.record LIMIT 1")
        .fetchone()[0]
        .isoformat()
        .startswith("2026-01-01")
    )
    assert db.execute("SELECT modality,quote_verified FROM fact.claim").fetchone() == (
        "plan",
        True,
    )
    assert result["record_count"] == 2
    assert (
        db.execute(
            "SELECT status FROM ops.run WHERE id=%s", (queued["run_id"],)
        ).fetchone()[0]
        == "succeeded"
    )


def test_changed_quote_never_published_and_mismatch_kept(harness):
    published, _, _ = publish_html(harness)
    payload = request(harness, published)
    reply = extraction("Die Strecke soll im Dezember 2026 öffnen.")
    result, _ = run_claim(harness, payload, reply)
    assert result["counters"]["rejected"] == 1 and result["record_count"] == 0
    assert harness["db"].execute("SELECT count(*) FROM fact.claim").fetchone()[0] == 0


def test_cumulative_batches_keep_conflicting_statements(harness):
    published, _, _ = publish_html(harness)
    first = request(harness, published)
    run_claim(harness, first, extraction("Die Strecke soll im Dezember 2025 öffnen."))
    second = request(harness, published, 2)
    reply = extraction(
        "Falls die Freigabe kommt, wird sie öffnen.",
        block_id="b2",
        date_raw=None,
        date_interval=None,
        condition_text="Falls die Freigabe kommt, wird sie öffnen",
    )
    result, _ = run_claim(harness, second, reply)
    db = harness["db"]
    assert (
        db.execute(
            "SELECT count(*) FROM core.records_at() WHERE kind='claim'"
        ).fetchone()[0]
        == 2
    )
    assert result["record_count"] == 4


def test_wrong_input_digest_prevents_model_call(harness):
    from railway_engine.documents.news.service import load_inputs

    published, _, _ = publish_html(harness)
    payload = request(harness, published)
    payload["input_digest"] = "0" * 64
    with pytest.raises(ValueError, match="digest"):
        load_inputs(
            harness["db"],
            harness["storage"],
            payload,
            actor_context={"workspace_id": harness["workspace"]},
        )
    assert harness["calls"] == []


def test_killed_at_publication(harness):
    from railway_engine.documents.news.extractor import ClaimExtractor
    from railway_engine.documents.news.publication import ClaimPublisher
    from railway_engine.documents.news.service import load_inputs

    published, _, _ = publish_html(harness)
    payload = request(harness, published)
    inputs = load_inputs(
        harness["db"],
        harness["storage"],
        payload,
        actor_context={"workspace_id": harness["workspace"]},
    )
    harness["replies"].append(
        {"extractions": [extraction("Die Strecke soll im Dezember 2025 öffnen.")]}
    )
    report = ClaimExtractor(harness["gateway"], prompt_version="N-test/1").extract(
        inputs["blocks"],
        metadata=inputs["metadata"],
        run_ref={"kind": "job", "run_id": harness["run_id"], "step": "test"},
    )
    from railway_engine.storage import Storage

    victim = psycopg.connect(harness["database"])
    pid = victim.info.backend_pid
    ClaimPublisher(victim, Storage(harness["storage"].root, victim)).publish(
        inputs, payload, report, harness["run_id"]
    )
    assert harness["db"].execute("SELECT count(*) FROM fact.claim").fetchone()[0] == 0
    harness["db"].execute("SELECT pg_terminate_backend(%s)", (pid,))
    victim.close()
    assert harness["db"].execute("SELECT count(*) FROM fact.claim").fetchone()[0] == 0
    db = harness["db"]
    with db.transaction():
        result = ClaimPublisher(db, harness["storage"]).publish(
            inputs, payload, report, harness["run_id"]
        )
    assert result["record_count"] == 2
    assert db.execute("SELECT count(*) FROM fact.claim").fetchone()[0] == 1
    assert len(harness["calls"]) == 1


def test_html_model_port_and_shared_image_contract_boundary(harness):
    from railway_engine.documents.news.ports import NewsParser
    from railway_engine.documents.parse.contracts import validate

    _published, handoff, _edition = publish_html(harness)
    parser = NewsParser(harness["storage"], handoff, run_id=harness["run_id"])
    model = parser.parse_structure(
        handoff["artifact_sha256"],
        {
            "media_type": "application/warc",
            "language_hint": "de",
            "doc_type_hint": "news_article",
            "page_range": None,
        },
        {"mode": "batch", "max_rung": "R0", "vision_token_budget": 0, "deadline_s": 60},
    )
    validate("doc-model", model)
    assert model["pages"] == [] and model["blocks"]
    # C's image manifest requires a PDF page. Do not invent HTML page images.
    with pytest.raises(ValueError):
        validate(
            "internal-ports",
            {
                "artifact_sha": handoff["artifact_sha256"],
                "renderer_version": "html/no-images",
                "pages": [],
            },
            "PageImageManifest",
        )


def test_missing_original_stops_claims_before_model(harness):
    from railway_engine.documents.news.service import load_inputs
    from railway_engine.storage import ArtifactUnavailable

    published, handoff, _ = publish_html(harness)
    payload = request(harness, published)
    (
        harness["storage"].root / harness["storage"].key(handoff["artifact_sha256"])
    ).unlink()
    with pytest.raises(ArtifactUnavailable):
        load_inputs(
            harness["db"], harness["storage"], payload, actor_context=handoff["context"]
        )
    assert harness["calls"] == []


def test_late_result_failure_rolls_back_claims_and_keeps_paid_response(harness):
    from jsonschema import ValidationError

    from railway_engine.documents.news.extractor import ClaimExtractor
    from railway_engine.documents.news.publication import ClaimPublisher
    from railway_engine.documents.news.service import ClaimService
    from railway_engine.jobs.worker import HandlerContext
    from railway_engine.storage import Storage

    published, _, _ = publish_html(harness)
    payload = request(harness, published)
    harness["replies"].append(
        {"extractions": [extraction("Die Strecke soll im Dezember 2025 öffnen.")]}
    )
    jobs = harness["jobs"]
    jobs.submit("doc.claim_extract@1", payload, "scheduled", context=harness["context"])
    claim = jobs.claim(
        "N-rollback", lanes=["model"], queue_keys=["batch.doc.claim_extract"]
    )

    class InvalidResultPublisher(ClaimPublisher):
        def publish(self, *args, **kwargs):
            return dict(super().publish(*args, **kwargs), unexpected=True)

    service = ClaimService(
        harness["db"],
        harness["storage"],
        ClaimExtractor(harness["gateway"], prompt_version="N-test/1"),
        lambda conn: InvalidResultPublisher(
            conn, Storage(harness["storage"].root, conn)
        ),
        writer_role=None,
    )
    with pytest.raises(ValidationError):
        service.run(HandlerContext(jobs, claim), payload)
    assert harness["db"].execute("SELECT count(*) FROM fact.claim").fetchone()[0] == 0
    assert (
        harness["db"].execute("SELECT count(*) FROM ops.model_call").fetchone()[0] == 1
    )
    service.publisher = lambda conn: ClaimPublisher(
        conn, Storage(harness["storage"].root, conn)
    )
    result = service.run(HandlerContext(jobs, claim), payload)
    assert result["record_count"] == 2 and len(harness["calls"]) == 1
