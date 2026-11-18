"""News job boundary tests; source bytes are synthetic, no network or database."""

import hashlib
from contextlib import contextmanager
from copy import deepcopy
from io import BytesIO
from types import SimpleNamespace
from uuid import uuid4

import pytest

from tests.engine.N.test_html import URL, warc_bytes


@pytest.fixture
def news_bytes():
    return warc_bytes()


@pytest.fixture
def news_payload(handoff, news_bytes):
    return dict(
        deepcopy(handoff),
        artifact_sha256=hashlib.sha256(news_bytes).hexdigest(),
        media_type="application/warc",
        source_url=URL,
        doc_type_hint="news_article",
        display="excerpt",
    )


def test_parse_job_routes_warc_without_constructing_pdf_services(news_payload, monkeypatch):
    from railway_engine.documents.parse.jobs import parse_job
    from railway_engine.documents.news import parse_service

    calls = []
    expected = object()

    @contextmanager
    def configured(ctx, payload):
        calls.append((ctx, payload))
        yield SimpleNamespace(run=lambda actual_ctx, actual_payload: expected)

    monkeypatch.setattr(parse_service, "configured_news_service", configured)
    ctx = object()
    assert parse_job(ctx, news_payload) is expected
    assert calls == [(ctx, news_payload)]


@pytest.mark.parametrize("processor_key",["doc.parse@1","doc.parse_on_request@2"])
def test_news_parse_job_returns_closed_result_and_bounded_children(news_payload, news_bytes,processor_key):
    from railway_engine.documents.news.parse_service import NewsParseService
    from railway_engine.documents.news.ports import NewsParser
    from railway_engine.documents.parse.contracts import validate, inline_schema
    from jsonschema import Draft202012Validator
    from railway_engine.documents.parse.publication import canonical_json, stable_id

    data = news_bytes
    sha = hashlib.sha256(data).hexdigest()
    opened = []

    class Source:
        def open(self, actual_sha, options):
            assert actual_sha == sha
            opened.append(options)
            return BytesIO(data)

    run_id = str(uuid4())
    reading_id = str(uuid4())
    edition_id = str(uuid4())
    document_id = str(uuid4())
    generations = {"passages": "a" * 64, "tables": "b" * 64}

    class Cursor:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            pass
        def execute(self, query, params):
            self.row = (document_id, generations) if "m.body" in query else (None,)
            return self
        def fetchone(self):
            return self.row

    class Connection:
        def cursor(self, **options):
            return Cursor()
    connection = Connection()
    completed = []
    calls = []

    class Jobs:
        @contextmanager
        def publication(self, claim):
            yield connection

        def complete(self, claim, result, *, connection, continuations):
            validate("doc-model", result, "ParseResult")
            completed.append((result, continuations))

    class Publisher:
        def publish(self, handoff, edition, run, *, input_manifest, family_update, reading_context, prepared):
            from railway_engine.documents.news.preparation import parse_result

            assert handoff == news_payload
            assert (edition, run) == (edition_id, run_id)
            validate("publication", family_update, "FamilyUpdate")
            assert family_update == {"families":["passages", "tables"], "pages":None, "expected_manifest_sha":None}
            assert input_manifest["inputs"][0]["sha256"] == sha
            assert input_manifest["recipe"]["pages"] == []
            assert prepared.article["artifact_sha"] == sha
            model = deepcopy(prepared.model)
            model["parse"]["parse_run_id"] = reading_id
            result = parse_result(model, "d" * 64, prepared.seconds)
            calls.append((reading_context, prepared))
            return {
                "parse_run_id": reading_id,
                "passage_ids": [stable_id(reading_id, b["block_id"]) for b in model["blocks"]],
                "parse_result": result,
            }

    parser = NewsParser(Source(), news_payload, run_id=run_id)
    context = dict(edition_id=edition_id, processor_key=processor_key, processor_version="1",
                   config_digest="a" * 64, role="primary", context=news_payload["context"])
    ctx = SimpleNamespace(jobs=Jobs(), claim=SimpleNamespace(run={"id": run_id}))
    service = NewsParseService(
        parser, lambda db: Publisher() if db is connection else None, context,
        policy={"mode": "batch", "max_rung": "R0", "vision_token_budget": 0, "deadline_s": 60},
        embedding={"embedding_model": "synthetic", "model_revision": "fixture/1", "keyword_engine": "builtin"},
        claims={"model": "unqualified", "prompt_version": "claims/1"},
        **({"continuations":()} if processor_key=="doc.parse_on_request@2" else {}),
    )
    result = service.run(ctx, news_payload)
    assert len(opened) == 1
    assert result["page_status"] == result["text_unavailable_pages"] == []
    assert result["counts"]["blocks"] > 0
    assert result["cost"]["model_calls"] == 0
    assert result["instruction_like_text"] == 1
    assert calls[0][0] == context
    children = completed[0][1]
    if processor_key=="doc.parse_on_request@2":
        assert children==[]
        return
    assert children[0]["processor_key"] == "doc.embed@1"
    assert children[0]["payload"]["document_id"] == document_id
    assert children[0]["payload"]["passages_sha"] == generations["passages"]
    assert children[0]["payload"]["tables_sha"] == generations["tables"]
    assert "reading_id" not in children[0]["payload"]
    Draft202012Validator(inline_schema({"$ref":
        "https://railway.invalid/contracts/jobs/doc.embed.payload.schema.json"})).validate(children[0]["payload"])
    claims = [c for c in children if c["processor_key"] == "doc.claim_extract@1"]
    blocks = [b for b in parser.prepared.model["blocks"] if b["text"] and b["strength"] != "generated"]
    for i, child in enumerate(claims):
        batch = blocks[i * 10:(i + 1) * 10]
        assert 1 <= len(child["payload"]["passage_ids"]) <= 10
        assert child["payload"]["source_generations"] == generations
        assert child["payload"]["input_digest"] == hashlib.sha256(
            canonical_json(dict(blocks=batch, source_generations=generations))).hexdigest()
        assert child["payload"]["reading_id"] == reading_id
    assert all(c["priority_class"] == news_payload["priority_class"] for c in children)


def test_news_reader_refuses_pdf_page_selection(news_payload):
    from railway_engine.documents.news.ports import NewsParser

    class NeverRead:
        def open(self, *args):
            pytest.fail("unsupported page selection must fail before opening source")

    parser = NewsParser(NeverRead(), news_payload, run_id=str(uuid4()))
    with pytest.raises(ValueError, match="page"):
        parser.parse_structure(news_payload["artifact_sha256"], {
            "media_type": "application/warc", "language_hint": "de",
            "doc_type_hint": "news_article", "page_range": [1],
        }, {"mode": "batch", "max_rung": "R0", "vision_token_budget": 0, "deadline_s": 60})


@pytest.mark.parametrize("field,value", [("display", "full"), ("retention", "excerpt_only")])
def test_news_reader_preserves_capture_rights(news_payload, field, value):
    from railway_engine.documents.news.ports import NewsParser

    # Only contract-valid capture policies reach the reader; none are upgraded.
    payload = dict(news_payload, **{field: value})
    from railway_engine.documents.parse.contracts import validate
    validate("handoff", payload)

    class NeverRead:
        def open(self, *args):
            pytest.fail("incompatible capture rights must fail before source I/O")

    parser = NewsParser(NeverRead(), payload, run_id=str(uuid4()))
    with pytest.raises(ValueError, match="F19"):
        parser.parse_structure(payload["artifact_sha256"], {
            "media_type": "application/warc", "language_hint": "de",
            "doc_type_hint": "news_article", "page_range": None,
        }, {"mode": "batch", "max_rung": "R0", "vision_token_budget": 0, "deadline_s": 60})
