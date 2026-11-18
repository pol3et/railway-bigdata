"""Actual bounded reader/canonical R/T, plus pending expanded F acceptance."""
from io import BytesIO
import json
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest

from .test_native_admission import FIXTURES, inputs
from .test_native_preparation import native_handoff


@pytest.fixture(scope="module")
def native_database():
    from infra.containers.test_support import migrated_test_database
    from railway_engine.documents.parse.jobs import register_processors
    from railway_engine.jobs import Jobs
    # Migrate once for the eleven formats, rather than keeping eleven databases.
    with migrated_test_database(None, "postgresql://postgres@127.0.0.1:55445/postgres") as url:
        register_processors(Jobs(url, backend="thin-ledger"))
        yield url


@pytest.mark.parametrize("fixture", inputs(), ids=lambda f:f["format"])
def test_native_publication_replay_retry_and_rollback(fixture, native_database, raw_root, handoff, policy):
    from railway_engine.db.time import CanonicalWriter
    from railway_engine.documents.native.service import NativeParser
    from railway_engine.documents.native.publication import NativePublisher
    from railway_engine.documents.native.sources import replay_many
    from railway_engine.documents.native.tables import normalize_native
    from railway_engine.documents.publication.lineage import parse_inputs
    from railway_engine.storage import Storage

    raw = (FIXTURES / fixture["path"]).read_bytes()
    request = native_handoff(fixture, handoff)
    with psycopg.connect(native_database) as db:
        source = db.execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic native','document') RETURNING id", (uuid4().hex,)).fetchone()[0]
        workspace = db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0]
        request["context"]["workspace_id"] = str(workspace)
        run = db.execute("INSERT INTO ops.run(processor_key,workspace_id,trigger,requested_by_kind,lane,queue_key,priority,idempotency_key,payload,max_attempts) VALUES ('doc.parse@1',%s,'manual','system','doc','fixture-seed',50,%s,'{}',2) RETURNING id", (workspace, uuid4().hex)).fetchone()[0]
        storage = Storage(raw_root, db)
        storage.put(BytesIO(raw), dict(source_id=str(source), artifact_class="document_original", durability="original",
            retention_class="original", run_id=str(run), media_type=request["media_type"]))
        rights = db.execute("INSERT INTO acq.rights_check(host,url,rights_case,retention,display) VALUES ('example.invalid',%s,%s,%s,%s) RETURNING id", tuple(request[k] for k in ("source_url","rights_case","retention","display"))).fetchone()[0]
        fetch = db.execute("INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at,rights_check_id) VALUES (%s,%s,%s,'{}','manual','local_import','new_bytes',%s,%s,%s) RETURNING id",
            (source, uuid4().hex, request["source_url"], request["artifact_sha256"], request["captured_at"], rights)).fetchone()[0]
        dataset = db.execute("INSERT INTO core.dataset(source_id,publisher_code,release_lineage,title,domain) VALUES (%s,'fixture','1','Native conformance','documents') RETURNING id", (source,)).fetchone()[0]
        edition = CanonicalWriter(db).register_edition(dict(dataset_id=str(dataset), edition_key=request["artifact_sha256"],
            first_fetch_id=str(fetch), captured_basis="captured", completeness="partial", scope={}))
        parser = NativeParser(storage, request, run_id=str(run))
        draft = parser.parse_structure(request["artifact_sha256"], dict(media_type=request["media_type"],
            language_hint=request["language_hint"], doc_type_hint=request["doc_type_hint"], page_range=None), policy)
        options = dict(locale="hu", publisher_family="hungarian_official", symbol_policy_version="1")
        tables = normalize_native(parser.prepared, raw, options)
        images = dict(artifact_sha=request["artifact_sha256"], renderer_version="unpaginated/1", pages=[])
        context = dict(edition_id=str(edition), processor_key="doc.parse@1", processor_version="1",
                       config_digest="a"*64, role="primary", context=request["context"])
        publisher = NativePublisher(db, storage, parser.prepared, table_options=options)
        body = parse_inputs(draft, images, context, settings=dict(table_options=options), code_path=__file__)
        update = dict(families=["passages","tables"], pages=None, expected_manifest_sha=None)
        def publish():
            return publisher.publish_document(draft, images, tables, context, input_manifest=body, family_update=update)
        with pytest.raises(RuntimeError, match="killed before publication commit"), db.transaction():
            assert publish()["status"] == "text_ready"
            raise RuntimeError("killed before publication commit")
        assert db.execute("SELECT count(*) FROM doc.document").fetchone()[0] == 0
        result = publish()
        assert result["status"] == "text_ready" and result["page_status"] == []
        assert db.execute("SELECT count(*) FROM doc.page").fetchone()[0] == 0
        rows = db.execute("SELECT p.text,e.original_locator,p.page_no,p.bbox FROM doc.passage p JOIN raw.evidence e ON e.id=p.evidence_id ORDER BY p.ordinal").fetchall()
        assert rows and all(page is None and box is None for text, proof, page, box in rows)
        assert replay_many(raw, [r[1]["native"] for r in rows]) == [r[0] for r in rows]
        before = tuple(db.execute("SELECT (SELECT count(*) FROM core.reading),(SELECT count(*) FROM raw.evidence),(SELECT count(*) FROM raw.artifact),(SELECT count(*) FROM doc.table_cell)").fetchone())
        assert publish() == result
        assert before == tuple(db.execute("SELECT (SELECT count(*) FROM core.reading),(SELECT count(*) FROM raw.evidence),(SELECT count(*) FROM raw.artifact),(SELECT count(*) FROM doc.table_cell)").fetchone())
        with storage.open(result["doc_model_sha256"], dict(purpose="replay", actor_context=request["context"])) as stream:
            model = json.load(stream)
        assert model["pages"] == []
        assert fixture["expected_quote"] in json.dumps(model, ensure_ascii=False)
        inputs_body = db.execute("SELECT m.body FROM core.reading r JOIN raw.manifest m ON m.sha256=r.input_manifest_sha WHERE r.id=%s", (result["parse_run_id"],)).fetchone()[0]
        assert len([v for v in inputs_body["inputs"] if v["role"] == "attachment"]) == 2
        # The numeric gate is deliberately unchanged: no native page status is
        # invented to qualify values before Q/ED accept an unpaginated policy.
        assert not any(row[0] for row in db.execute("SELECT verified_numeric FROM admin.v_document_numeric_quality"))
        from railway_engine.documents.load.service import KeywordOnly
        from railway_engine.documents.search import SearchService
        search = SearchService(db, embedder=KeywordOnly(), storage=storage)
        config = dict(embedding_model=search.embedder.model, model_revision=search.embedder.revision,
                      keyword_engine="builtin")
        indexed = search.index_reading(result["parse_run_id"], config)
        assert indexed["chunks"] > 0 and indexed["embeddings"] == 0 and indexed["failures"]
        answer = search.search_passages("Bahn")
        assert answer["hits"] and all(hit["page"] is None for hit in answer["hits"])
        hit = next(hit for hit in answer["hits"] if "Bahn" in hit["snippet"])
        window = search.read_passage(hit["passage_id"], 0, 1500)
        assert window["evidence_id"] == hit["evidence_id"] and window["untrusted"] is True
        assert window["locator"]["page"] is None and window["locator"]["boxes_pt"] == []
        assert "Bahn" in window["text"]
        chunk_count = db.execute("SELECT count(*) FROM doc.chunk").fetchone()[0]
        assert search.index_reading(result["parse_run_id"], config) == indexed
        assert db.execute("SELECT count(*) FROM doc.chunk").fetchone()[0] == chunk_count
        db.rollback()
