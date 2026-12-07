"""Real capture/runner/writer integration for saved news; no HTTP/model calls."""

import hashlib
import json
from dataclasses import asdict
from io import BytesIO
from uuid import uuid4

import pytest

from tests.engine.N.test_html import URL, warc_bytes


@pytest.fixture
def captured_news(db, database, raw_root, tmp_path, monkeypatch,request):
    from railway_engine.db.time import CanonicalWriter
    from railway_engine.documents.news.jobs import register_processors as register_claims
    from railway_engine.documents.parse.jobs import register_processors
    from railway_engine.documents.search.jobs import register_processors as register_search
    from railway_engine.jobs import JobContext, Jobs
    from railway_engine.storage import Storage

    config = {
        "policy": {"mode": "batch", "max_rung": "R3", "vision_token_budget": 0, "deadline_s": 60},
        "embedding": {"embedding_model": "BAAI/bge-m3", "model_revision": "fixture/1", "keyword_engine": "builtin"},
        "claims": {"model": "unqualified", "prompt_version": "claims/1"},
        "publisher_family": "german_official", "docling_artifacts_path": str(tmp_path / "absent-models"),
        "output_dir": str(tmp_path / "measurements"),
    }
    if getattr(request.node,"callspec",None) and request.node.callspec.params.get("processor_key")=="doc.parse_on_request@2":
        config["policy"].update(max_rung="R4",vision_token_budget=9999)
    config_path = tmp_path / "parse.json"
    config_path.write_text(json.dumps(config))
    monkeypatch.setenv("RAIL_PARSE_CONFIG", str(config_path))
    monkeypatch.setenv("RAIL_RAW_ROOT", str(raw_root))
    monkeypatch.setenv("RAIL_ADMIN_RO_DATABASE_URL", database)
    monkeypatch.setenv("RAIL_DATABASE_URL", database)
    jobs = Jobs(database, backend="thin-ledger")
    register_processors(jobs, config)
    register_search(jobs)
    register_claims(jobs)
    source = db.execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic news job','news') RETURNING id", (uuid4().hex,)).fetchone()[0]
    workspace = db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0]
    context = JobContext(workspace, uuid4())
    storage = Storage(raw_root, db)
    data = warc_bytes()
    artifact = storage.put(BytesIO(data), dict(source_id=str(source), artifact_class="warc",
        durability="original", retention_class="original", run_id=None, media_type="application/warc"))
    fetch = db.execute("INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at) VALUES (%s,%s,%s,'{}','manual','local_import','new_bytes',%s,'2026-01-01') RETURNING id", (source, uuid4().hex, URL, artifact["sha256"])).fetchone()[0]
    writer = CanonicalWriter(db)
    dataset = writer.create_dataset(dict(source_id=str(source), publisher_code=uuid4().hex,
        release_lineage="1", title="Synthetic news job", domain="documents"))
    edition = writer.register_edition(dict(dataset_id=str(dataset), edition_key=artifact["sha256"],
        first_fetch_id=str(fetch), captured_basis="captured", completeness="partial", scope={}))
    handoff = dict(artifact_sha256=hashlib.sha256(data).hexdigest(), media_type="application/warc",
        source_url=URL, captured_at="2026-01-01T00:00:00Z", language_hint="de", doc_type_hint="news_article",
        retention="original_bytes", display="excerpt", rights_case="R3", priority_class="scheduled",
        trigger="batch", pages=None, conversation_id=None, turn_id=None,
        context={k: str(v) if v is not None else None for k, v in asdict(context).items()})
    return dict(db=db, jobs=jobs, context=context, handoff=handoff, storage=storage,
                edition=str(edition), data=data, config=config)


@pytest.mark.parametrize("processor_key", ["doc.parse@1","doc.parse_on_request@1","doc.parse_on_request@2"])
def test_real_news_parse_job_publishes_and_replays(captured_news, processor_key):
    from railway_engine.documents.news.html import resolve_warc_region
    from railway_engine.documents.parse.contracts import validate
    from railway_engine.documents.parse.jobs import parse_job
    from railway_engine.jobs.worker import HandlerContext

    h = captured_news
    payload = h["handoff"]
    on_request=processor_key!="doc.parse@1"
    if on_request:
        payload.update(trigger="on_request", priority_class="interactive")
    key = processor_key
    queued = h["jobs"].submit(key, payload, payload["priority_class"], context=h["context"])
    claim = h["jobs"].claim("news-test", lanes=["doc"], queue_keys=["documents-express" if on_request else "documents"])
    result = parse_job(HandlerContext(h["jobs"], claim), payload)
    validate("doc-model", result, "ParseResult")
    assert result["status"] == "text_ready"
    assert h["db"].execute("SELECT doc_type FROM doc.document").fetchone() == ("news_article",)
    assert h["db"].execute("SELECT count(*) FROM doc.page").fetchone()[0] == 0
    assert h["db"].execute("SELECT count(*) FROM ops.run WHERE processor_key='doc.page_images@1'").fetchone()[0] == 0
    assert h["db"].execute("SELECT count(*) FROM ops.model_call").fetchone()[0] == 0
    with h["storage"].open(result["doc_model_sha256"], {"purpose": "test", "actor_context": payload["context"]}) as stream:
        model = json.load(stream)
    for block in model["blocks"]:
        assert resolve_warc_region(h["data"], URL, block["regions"][0], expected_sha=payload["artifact_sha256"]) == block["text"]
    before = h["db"].execute("SELECT (SELECT count(*) FROM core.reading),(SELECT count(*) FROM doc.passage),(SELECT count(*) FROM raw.evidence)").fetchone()
    duplicate = h["jobs"].submit(key, payload, payload["priority_class"], context=h["context"])
    assert duplicate["duplicate_of"] == queued["run_id"]
    assert h["db"].execute("SELECT (SELECT count(*) FROM core.reading),(SELECT count(*) FROM doc.passage),(SELECT count(*) FROM raw.evidence)").fetchone() == before
    assert h["jobs"].wait(queued["run_id"], 0, context=h["context"])["status"] == "succeeded"
    assert h["db"].execute("SELECT count(*) FROM ops.run WHERE parent_run_id=%s AND processor_key='doc.embed@1'", (queued["run_id"],)).fetchone()[0] == (0 if key=="doc.parse_on_request@2" else 1)
    if key=="doc.parse_on_request@2":
        assert h["db"].execute("SELECT count(*) FROM ops.run WHERE parent_run_id=%s",(queued["run_id"],)).fetchone()[0]==0


def test_news_job_failure_rolls_back_reading_and_passages(captured_news, monkeypatch):
    from railway_engine.documents.parse.jobs import parse_job
    from railway_engine.jobs.worker import HandlerContext

    h = captured_news
    queued = h["jobs"].submit("doc.parse@1", h["handoff"], "scheduled", context=h["context"])
    claim = h["jobs"].claim("news-test", lanes=["doc"], queue_keys=["documents"])

    def interrupted(*args, **kwargs):
        raise RuntimeError("synthetic failure before job completion")

    monkeypatch.setattr(h["jobs"], "complete", interrupted)
    with pytest.raises(RuntimeError, match="synthetic failure"):
        parse_job(HandlerContext(h["jobs"], claim), h["handoff"])
    assert h["db"].execute("SELECT count(*) FROM doc.document").fetchone()[0] == 0
    assert h["db"].execute("SELECT count(*) FROM core.reading").fetchone()[0] == 0
    assert h["db"].execute("SELECT count(*) FROM doc.passage").fetchone()[0] == 0
    assert h["jobs"].wait(queued["run_id"], 0, context=h["context"])["status"] == "running"
