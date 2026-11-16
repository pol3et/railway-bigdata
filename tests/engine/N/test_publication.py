"""Actual publication/rollback/lease tests; synthetic WARC and recorded model wire."""

from io import BytesIO
from uuid import uuid4

import psycopg
import pytest

from .test_checks import extraction
from .test_html import URL, warc_bytes


def publish_html(harness, html=None):
    from railway_engine.db.time import CanonicalWriter
    from railway_engine.documents.news.publication import NewsPublisher

    # CLI/extractor tests import this helper through an older partial fixture.
    if (
        harness["db"].execute("SELECT to_regclass('raw.manifest')").fetchone()[0]
        is None
    ):
        from infra.containers.platform_ops import migrate, ROOT

        import json

        applied = {
            r[0]
            for r in harness["db"].execute("SELECT file FROM rail_migrations.applied")
        }
        entries = json.loads((ROOT / "contracts/migrations.json").read_text())[
            "migrations"
        ]
        owners = {v["owner"] for v in entries if v["file"] in applied} | {
            "TC",
            "EI",
            "EP",
            "JS",
        }
        from contextlib import redirect_stdout
        from io import StringIO

        with redirect_stdout(StringIO()):
            migrate(ROOT, harness["db"].info.dsn, owners=owners)
    data = warc_bytes() if html is None else warc_bytes(html)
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
        result = publisher.publish(
            handoff,
            str(edition),
            harness["run_id"],
            **news_inputs(harness, handoff, edition),
        )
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


def run_claim(harness, payload, reply, *, output_dir=None):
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
        output_dir=output_dir,
    )
    return service.run(HandlerContext(jobs, claim), payload), queued


def test_html_publication_and_f19(harness):
    from railway_engine.documents.news.publication import NewsPublisher
    from railway_engine.documents.parse.contracts import validate

    result, handoff, edition = publish_html(harness)
    again = NewsPublisher(harness["db"], harness["storage"]).publish(
        handoff, edition, harness["run_id"], **news_inputs(harness, handoff, edition)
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
        inputs,
        payload,
        report,
        harness["run_id"],
        **claim_inputs(harness, inputs, payload, report),
    )
    assert harness["db"].execute("SELECT count(*) FROM fact.claim").fetchone()[0] == 0
    harness["db"].execute("SELECT pg_terminate_backend(%s)", (pid,))
    victim.close()
    assert harness["db"].execute("SELECT count(*) FROM fact.claim").fetchone()[0] == 0
    db = harness["db"]
    with db.transaction():
        result = ClaimPublisher(db, harness["storage"]).publish(
            inputs,
            payload,
            report,
            harness["run_id"],
            **claim_inputs(harness, inputs, payload, report),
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


def test_late_result_failure_rolls_back_claims_and_keeps_paid_response(
    harness, monkeypatch
):
    from jsonschema import ValidationError

    from railway_engine.documents.news.extractor import ClaimExtractor
    from railway_engine.documents.news.publication import ClaimPublisher
    from railway_engine.documents.news.service import ClaimService
    from railway_engine.jobs.worker import HandlerContext
    from railway_engine.storage import Storage

    from functools import partial

    monkeypatch.setattr(
        harness["gateway"], "complete", partial(harness["gateway"].complete, reuse=True)
    )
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


def test_old_parse_cannot_replace_newer_claim_reading(harness):
    from railway_engine.documents.news.publication import NewsPublisher
    from railway_engine.documents.news.service import load_inputs

    published, handoff, edition = publish_html(harness)
    payload = request(harness, published)
    with harness["db"].transaction():
        NewsPublisher(harness["db"], harness["storage"]).publish(
            handoff,
            edition,
            harness["run_id"],
            **news_inputs(harness, handoff, edition),
            reading_context={
                "processor_key": "doc.parse@1",
                "processor_version": "1",
                "role": "primary",
                "config_digest": "e" * 64,
            },
        )
    with pytest.raises(ValueError, match="current_primary"):
        load_inputs(
            harness["db"], harness["storage"], payload, actor_context=handoff["context"]
        )


def test_promise_and_outcome_with_pending_human_sample(harness, tmp_path):
    import json

    source = '<html lang="en"><body><article><p>The railway will open in December 2025.</p><p>The railway opened on 14 December 2025.</p></article></body></html>'
    published, _, _ = publish_html(harness, source)
    first = request(harness, published, 0)
    run_claim(
        harness,
        first,
        extraction(
            "The railway will open in December 2025.",
            block_id="b0",
            date_raw="December 2025",
        ),
    )
    second = request(harness, published, 1)
    result, queued = run_claim(
        harness,
        second,
        extraction(
            "The railway opened on 14 December 2025.",
            block_id="b1",
            kind="report_of_fact",
            determination="actual",
            date_raw="14 December 2025",
            date_interval={
                "start": "2025-12-14",
                "end": "2025-12-15",
                "precision": "day",
            },
        ),
        output_dir=tmp_path,
    )
    report = json.loads((tmp_path / (str(queued["run_id"]) + ".json")).read_text())
    assert report["report"]["human_sample"]["status"] == "pending"
    assert report["report"]["human_sample"]["reviewed"] == 0
    assert report["report"]["human_sample"]["available"] == 1
    assert report["report"]["model"] == "synthetic"
    assert result["counters"]["quote_verified"] == 1
    rows = (
        harness["db"]
        .execute(
            "SELECT s.statement_role,s.value_date FROM core.records_at() r JOIN fact.statement s ON s.id=r.id ORDER BY s.statement_role"
        )
        .fetchall()
    )
    assert [(row[0], row[1].isoformat()) for row in rows] == [
        ("outcome", "2025-12-14"),
        ("promise", "2025-12-01"),
    ]


def test_value_mismatch_is_retained_as_review_text_not_number(harness):
    source = '<html lang="en"><body><article><p>The railway budget is 1.2 million EUR.</p></article></body></html>'
    published, _, _ = publish_html(harness, source)
    payload = request(harness, published, 0)
    result, _ = run_claim(
        harness,
        payload,
        extraction(
            "The railway budget is 1.2 million EUR.",
            block_id="b0",
            property="budget",
            value_raw="1.2 million EUR",
            value="1.2",
            unit="EUR",
            currency="EUR",
            date_raw=None,
            date_interval=None,
        ),
    )
    assert result["counters"]["needs_review"] == 1
    db = harness["db"]
    assert db.execute("SELECT quote_verified FROM fact.claim").fetchone() == (False,)
    assert db.execute("SELECT value_type,value_num FROM fact.statement").fetchone() == (
        "text",
        None,
    )
    assert db.execute("SELECT count(*) FROM fact.money_flow").fetchone()[0] == 0


def test_exact_budget_has_money_kind_and_claim_reference(harness):
    from decimal import Decimal

    source = '<html lang="en"><body><article><p>The railway budget is 1.2 million EUR.</p></article></body></html>'
    published, _, _ = publish_html(harness, source)
    payload = request(harness, published, 0)
    result, _ = run_claim(
        harness,
        payload,
        extraction(
            "The railway budget is 1.2 million EUR.",
            block_id="b0",
            property="budget",
            value_raw="1.2 million EUR",
            value="1200000",
            unit="EUR",
            currency="EUR",
            date_raw=None,
            date_interval=None,
        ),
    )
    assert result["record_count"] == 3
    assert harness["db"].execute(
        "SELECT m.kind,m.amount,m.currency FROM fact.claim c JOIN fact.statement s ON s.id=c.statement_id JOIN fact.money_flow m ON m.id=s.value_ref"
    ).fetchone() == ("budget", Decimal(1200000), "EUR")


@pytest.fixture
def database():
    from infra.containers.test_support import migrated_test_database

    with migrated_test_database(
        None, "postgresql://postgres@127.0.0.1:55430/postgres"
    ) as url:
        yield url


def news_inputs(harness, handoff, edition):
    from railway_engine.documents.publication.lineage import input_manifest, input_entry

    parent = (
        harness["db"]
        .execute(
            "SELECT generation_manifest_sha FROM doc.document WHERE edition_id=%s",
            (edition,),
        )
        .fetchone()
    )
    body = input_manifest(
        [input_entry(handoff["artifact_sha256"], "data", "synthetic-warc/1")],
        processor_key="doc.parse@1",
        processor_version="1",
        code_path=__file__,
        settings={"fixture": "N-html"},
        pages=[],
        models=[],
        parents=[],
    )
    return dict(
        input_manifest=body,
        family_update=dict(
            families=["passages", "tables"],
            pages=None,
            expected_manifest_sha=parent[0] if parent else None,
        ),
    )


def claim_inputs(harness, inputs, payload, report):
    from railway_engine.documents.news.service import claim_inputs as recipe

    return dict(
        input_manifest=recipe(harness["db"], inputs, payload, report),
        family_update=dict(
            families=["claims"],
            pages=None,
            expected_manifest_sha=inputs["generation_manifest_sha"],
        ),
    )


def test_claim_payload_binds_selected_source_generations(harness):
    from railway_engine.documents.news.service import load_inputs

    published, handoff, _ = publish_html(harness)
    payload = request(harness, published)
    assert payload["source_generations"]["passages"]
    changed = dict(
        payload,
        source_generations=dict(payload["source_generations"], passages="f" * 64),
    )
    with pytest.raises(ValueError, match="source_generation_mismatch"):
        load_inputs(
            harness["db"], harness["storage"], changed, actor_context=handoff["context"]
        )
