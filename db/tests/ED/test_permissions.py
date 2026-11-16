"""Real PostgreSQL policy parity and reader-only permissions."""

import os
import sys
from pathlib import Path

import psycopg
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from infra.containers.test_support import migrated_test_database


@pytest.fixture
def database():
    port = os.environ.get("RAIL_TEST_POSTGRES_PORT", "55430")
    with migrated_test_database(
        None, f"postgresql://postgres@localhost:{port}/postgres"
    ) as url:
        yield url


def test_python_sql_policy_parity(database):
    from railway_engine.documents.tables.quality import numeric_quality

    with psycopg.connect(database, autocommit=True) as db:
        for flags in (
            [],
            ["revised"],
            ["unit_unknown"],
            ["header_unresolved"],
            ["year_unresolved"],
            ["year_not_applicable"],
            ["future"],
            [None],
            None,
        ):
            for value in (None, "12"):
                for status in (
                    "accepted",
                    "accepted_with_flags",
                    "needs_review",
                    "other",
                ):
                    py = numeric_quality(
                        dict(
                            value_num=value,
                            strength="text_layer_verified",
                            flags=flags,
                            year_provenance="human",
                        ),
                        status,
                        "original_bytes",
                    )["verified_numeric"]
                    sql = db.execute(
                        "SELECT doc.numeric_eligible(%s,'text_layer_verified',%s,%s,true)",
                        (value, status, flags),
                    ).fetchone()[0]
                    assert py == sql, (flags, value, status)
        assert (
            db.execute(
                "SELECT doc.numeric_eligible(12,'text_layer_verified','accepted','{}',false)"
            ).fetchone()[0]
            is False
        )


def test_policy_and_reader_writer_permissions(database):
    with psycopg.connect(database, autocommit=True) as db:
        for role in ("rail_document_reader", "admin_ro"):
            db.execute(f"SET ROLE {role}")
            assert db.execute(
                "SELECT doc.numeric_eligible(1,'native_verified','accepted','{}',true)"
            ).fetchone()[0]
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute(
                    "SELECT doc.record_reader_cells(gen_random_uuid(),gen_random_uuid(),'[]')"
                )
            db.execute("RESET ROLE")
        db.execute("SET ROLE admin_ro")
        assert (
            db.execute(
                "SELECT * FROM admin.v_document_numeric_quality LIMIT 1"
            ).fetchall()
            == []
        )


from tests.engine.Q.conftest import make_draft
from tests.engine.Q.test_enrichment import seeded, config
from uuid import uuid4
from datetime import UTC, datetime
from psycopg.types.json import Jsonb


def comparison_run(seed):
    from railway_engine.evaluation.documents.jobs import register_processors
    from railway_engine.jobs.runner import JobContext

    register_processors(seed["jobs"])
    payload = dict(
        gold_set_digest="c" * 64,
        left_reader_revision="synthetic/1",
        right_reader_revision="synthetic/2",
        page_ids=["test"],
    )
    context = JobContext(workspace_id=seed["workspace"], request_id=uuid4())
    queued = seed["jobs"].submit("doc.compare@1", payload, "scheduled", context=context)
    claim = seed["jobs"].claim(
        "ed-test", lanes=["doc"], queue_keys=["document-quality"]
    )
    return queued, claim, payload, context


def clone_reading(seed, run, *, role="shadow", flag=None, checked=True):
    """Explicit synthetic historical publication fixture, bypasses production normalizer."""
    db = seed["db"]
    original = seed["original"]["parse_run_id"]
    reading = str(uuid4())
    table, passage, evidence = map(str, (uuid4(), uuid4(), uuid4()))
    from railway_engine.storage.manifests import ManifestStore, canonical_bytes
    from railway_engine.documents.publication.lineage import input_manifest, input_entry
    from io import BytesIO

    key, version, parent, source = db.execute(
        "SELECT r.processor_key,r.processor_version,r.input_manifest_sha,d.source_id FROM core.reading r JOIN core.edition e ON e.id=r.edition_id JOIN core.dataset d ON d.id=e.dataset_id WHERE r.id=%s",
        (original,),
    ).fetchone()
    annotation = dict(
        reading_id=reading,
        table_id=table,
        passage_id=passage,
        evidence_id=evidence,
        checked=checked,
        flags=[flag] if flag else [],
        value_num="12.5",
        strength="text_layer_verified",
        role=role,
    )
    attachment = seed["store"].put(
        BytesIO(canonical_bytes(annotation)),
        dict(
            source_id=str(source),
            run_id=str(run),
            artifact_class="upload",
            durability="original",
            retention_class="original",
            media_type="application/json",
        ),
    )["sha256"]
    pin = ManifestStore(db, seed["store"]).put(
        "input_manifest",
        input_manifest(
            [input_entry(attachment, "attachment", "sha256:" + attachment)],
            processor_key=key,
            processor_version=version,
            code_path=__file__,
            settings={"fixture": "ED historical numeric projection"},
            pages=[1],
            models=[],
            parents=[parent],
        ),
        source_id=source,
        run_id=str(run),
    )
    db.execute(
        "INSERT INTO core.reading SELECT (jsonb_populate_record(NULL::core.reading,to_jsonb(r.*)||%s)).* FROM core.reading r WHERE id=%s",
        (
            Jsonb(
                dict(
                    id=reading,
                    input_manifest_sha=pin,
                    run_id=str(run),
                    role=role,
                    config_digest=uuid4().hex * 2,
                    published_at=db.execute("SELECT clock_timestamp()")
                    .fetchone()[0]
                    .isoformat(),
                )
            ),
            original,
        ),
    )
    db.execute(
        "INSERT INTO doc.parse_run SELECT (jsonb_populate_record(NULL::doc.parse_run,to_jsonb(r.*)||%s)).* FROM doc.parse_run r WHERE reading_id=%s",
        (Jsonb(dict(reading_id=reading)), original),
    )
    db.execute(
        "INSERT INTO doc.page SELECT (jsonb_populate_record(NULL::doc.page,to_jsonb(r.*)||%s)).* FROM doc.page r WHERE reading_id=%s",
        (Jsonb(dict(reading_id=reading, status="accepted")), original),
    )
    old = db.execute(
        "SELECT id,passage_id FROM doc.doc_table WHERE reading_id=%s", (original,)
    ).fetchone()
    db.execute(
        "INSERT INTO doc.passage SELECT (jsonb_populate_record(NULL::doc.passage,to_jsonb(r.*)||%s)).* FROM doc.passage r WHERE id=%s",
        (Jsonb(dict(id=passage, reading_id=reading)), old[1]),
    )
    checks = (
        {"items": [{"code": "numeric_quality_v1", "status": "pass"}]} if checked else {}
    )
    db.execute(
        "INSERT INTO doc.doc_table SELECT (jsonb_populate_record(NULL::doc.doc_table,to_jsonb(r.*)||%s)).* FROM doc.doc_table r WHERE id=%s",
        (
            Jsonb(
                dict(id=table, reading_id=reading, passage_id=passage, checks=checks)
            ),
            old[0],
        ),
    )
    db.execute(
        "INSERT INTO raw.evidence SELECT (jsonb_populate_record(NULL::raw.evidence,to_jsonb(e)||%s)).* FROM raw.evidence e JOIN doc.table_cell c ON c.evidence_id=e.id WHERE c.table_id=%s LIMIT 1",
        (
            Jsonb(
                dict(
                    id=evidence,
                    selector_digest=uuid4().hex * 2,
                    selector_type="table_cell",
                    strength="text_layer_verified",
                )
            ),
            old[0],
        ),
    )
    db.execute(
        "INSERT INTO doc.table_cell SELECT (jsonb_populate_record(NULL::doc.table_cell,to_jsonb(r.*)||%s)).* FROM doc.table_cell r WHERE table_id=%s LIMIT 1",
        (
            Jsonb(
                dict(
                    table_id=table,
                    evidence_id=evidence,
                    strength="text_layer_verified",
                    flags=[flag] if flag else [],
                    value_num="12.5",
                    missing_reason=None,
                    value_status="observed",
                )
            ),
            old[0],
        ),
    )
    if role == "primary":
        from railway_engine.documents.publication.families import publish_rows

        document, head = db.execute(
            "SELECT d.id,d.generation_manifest_sha FROM doc.doc_table t JOIN doc.document d ON d.id=t.document_id WHERE t.id=%s",
            (table,),
        ).fetchone()
        pages = [
            dict(reading_id=reading, page_no=p[0])
            for p in db.execute(
                "SELECT page_no FROM doc.page WHERE reading_id=%s ORDER BY page_no",
                (reading,),
            )
        ]
        publish_rows(
            db,
            seed["store"],
            document,
            reading,
            pin,
            dict(tables=[dict(id=table)], passages=[dict(id=passage)], pages=pages),
            dict(families=["tables"], pages=None, expected_manifest_sha=head),
        )
    return reading, table, evidence


def test_historical_projection_matches_admin_and_serving(seeded):
    seed = seeded
    for checked, flag in [(True, "unit_unknown"), (False, None), (True, None)]:
        reading, table, eid = clone_reading(
            seed, seed["run_id"], role="primary", checked=checked, flag=flag
        )
        expected = (
            "text_layer_verified" if checked and not flag else "text_layer_unchecked"
        )
        assert (
            seed["db"]
            .execute(
                "SELECT effective_strength FROM admin.v_document_numeric_quality WHERE table_id=%s",
                (table,),
            )
            .fetchone()[0]
            == expected
        )
        seed["db"].execute("SET ROLE rail_document_reader")
        assert (
            seed["db"]
            .execute(
                "SELECT strength FROM agent_v.table_cells WHERE table_id=%s", (table,)
            )
            .fetchone()[0]
            == expected
        )
        assert (
            seed["db"]
            .execute("SELECT strength FROM agent_v.evidence WHERE id=%s", (eid,))
            .fetchone()[0]
            == expected
        )
        seed["db"].execute("RESET ROLE")


def test_each_reader_cell_kept_separately_and_duplicate_noop(seeded):
    _, claim, _, _ = comparison_run(seeded)
    readings = [clone_reading(seeded, claim.run["id"]) for _ in range(2)]
    for i, (reading, table, _) in enumerate(readings):
        rows = [
            dict(
                table_id=table,
                r=1,
                c=1,
                page_no=1,
                reader=["text_layer", "structural"][i],
                text=str(12 + i),
                value_norm=str(12 + i),
                unit="EUR",
                bbox=[110, 35, 195, 55],
                bbox_norm=[0.1, 0.1, 0.2, 0.2],
            )
        ]
        seeded["db"].execute("SET ROLE doc_writer")
        assert (
            seeded["db"]
            .execute(
                "SELECT doc.record_reader_cells(%s,%s,%s)",
                (claim.run["id"], reading, Jsonb(rows)),
            )
            .fetchone()[0]
            == 1
        )
        assert (
            seeded["db"]
            .execute(
                "SELECT doc.record_reader_cells(%s,%s,%s)",
                (claim.run["id"], reading, Jsonb(rows)),
            )
            .fetchone()[0]
            == 0
        )
        rows[0]["value_norm"] = "999"
        with pytest.raises(psycopg.errors.CheckViolation):
            seeded["db"].execute(
                "SELECT doc.record_reader_cells(%s,%s,%s)",
                (claim.run["id"], reading, Jsonb(rows)),
            )
        seeded["db"].execute("RESET ROLE")
    assert (
        seeded["db"].execute("SELECT count(*) FROM doc.reader_cell").fetchone()[0] == 2
    )
    assert (
        seeded["db"]
        .execute(
            "SELECT count(*) FROM agent_v.table_cells WHERE table_id=ANY(%s::uuid[])",
            ([x[1] for x in readings],),
        )
        .fetchone()[0]
        == 0
    )


@pytest.mark.parametrize("failure", ["cancel", "timeout", "save"])
def test_cancel_timeout_save_roll_back_rows_and_result(seeded, failure):
    from railway_engine.jobs.runner import LeaseLost

    _, claim, _, _ = comparison_run(seeded)
    reading, table, _ = clone_reading(seeded, claim.run["id"])
    rows = [
        dict(
            table_id=table,
            r=1,
            c=1,
            page_no=1,
            reader="text_layer",
            text="12",
            value_norm="12",
            unit="EUR",
            bbox=None,
            bbox_norm=None,
        )
    ]
    if failure == "cancel":
        seeded["db"].execute(
            "UPDATE ops.run SET cancel_requested=true WHERE id=%s", (claim.run["id"],)
        )
    if failure == "timeout":
        seeded["db"].execute(
            "UPDATE ops.run SET lease_expires_at=now()-interval '1 second' WHERE id=%s",
            (claim.run["id"],),
        )
    with pytest.raises((LeaseLost, RuntimeError)):
        with seeded["jobs"].publication(claim) as db:
            db.execute(
                "SELECT doc.record_reader_cells(%s,%s,%s)",
                (claim.run["id"], reading, Jsonb(rows)),
            )
            raise RuntimeError("synthetic interrupted save")
    assert (
        seeded["db"].execute("SELECT count(*) FROM doc.reader_cell").fetchone()[0] == 0
    )
    assert (
        seeded["db"]
        .execute("SELECT result FROM ops.run WHERE id=%s", (claim.run["id"],))
        .fetchone()[0]
        is None
    )


def test_comparison_publishes_real_shadow_rows_and_registered_trace(seeded):
    import json
    import hashlib
    from time import monotonic
    from psycopg.rows import dict_row
    from railway_engine.jobs.worker import HandlerContext
    from railway_engine.evaluation.documents.runner import compare
    from railway_engine.evaluation.documents.readers import TextLayerReader
    from railway_engine.evaluation.documents.jobs import publish

    _, claim, _, _ = comparison_run(seeded)
    sha = seeded["payload"]["artifact_sha"]
    source = seeded["store"].root / "sha256" / sha[:2] / sha[2:4] / sha
    gold = dict(
        page_id="synthetic",
        page_no=1,
        language="en",
        page_kind="table",
        artifact_sha256=sha,
        human_confirmed=True,
        confirmed_by=str(uuid4()),
        confirmed_at="2026-11-16T00:00:00Z",
        regions=[],
        reading_order=[],
        cells=[
            dict(
                table_id="t",
                r=1,
                c=1,
                text="12.50",
                value_num="12.50",
                unit="EUR",
                row_header=["Rail"],
                col_header=["2025 EUR"],
                year=2025,
                year_required=True,
                bbox_norm=[0.17, 0.04, 0.4, 0.08],
            )
        ],
    )
    manifest = dict(
        pages=[
            dict(
                gold=gold,
                source_path=str(source),
                captured_at="2026-11-15T00:00:00Z",
                primary_reading_id=seeded["original"]["parse_run_id"],
                required_facts=[],
            )
        ],
        release_reader="text_layer",
        target=10,
        questions=[],
    )
    deadline = monotonic() + 30
    report = compare(
        manifest,
        dict(text_layer=TextLayerReader()),
        deadline=deadline,
        cancel=lambda: False,
    )
    with psycopg.connect(
        seeded["dsn"], autocommit=True, row_factory=dict_row
    ) as reader:
        result = publish(
            HandlerContext(seeded["jobs"], claim),
            manifest,
            report,
            raw_root=seeded["store"].root,
            reader=reader,
            deadline=deadline,
            cancel=lambda: False,
        )
    assert result["record_count"] == 1 and len(result["output_ids"]) == 1
    db = seeded["db"]
    assert (
        db.execute(
            "SELECT status FROM ops.run WHERE id=%s", (claim.run["id"],)
        ).fetchone()[0]
        == "succeeded"
    )
    assert (
        db.execute(
            "SELECT artifact_class FROM raw.artifact WHERE sha256=%s",
            (result["artifact_sha"],),
        ).fetchone()[0]
        == "trace_log"
    )
    assert (
        db.execute(
            "SELECT count(*) FROM doc.reader_cell WHERE reading_id=%s",
            (result["output_ids"][0],),
        ).fetchone()[0]
        == 1
    )
    pin = db.execute(
        "SELECT input_manifest_sha FROM core.reading WHERE id=%s",
        (result["output_ids"][0],),
    ).fetchone()[0]
    from railway_engine.storage.manifests import ManifestStore

    body = db.execute(
        "SELECT body FROM raw.manifest WHERE sha256=%s", (pin,)
    ).fetchone()[0]
    assert body["recipe"]["processor_key"] == "doc.compare@1"
    assert body["parent_manifests"]
    assert any(i["role"] == "attachment" for i in body["inputs"])
    ManifestStore(db, seeded["store"]).verify(pin)
    assert not db.execute(
        "SELECT id FROM agent_v.document_readings() WHERE id=%s",
        (result["output_ids"][0],),
    ).fetchall()


def test_failed_readers_still_register_failure_trace(seeded):
    from time import monotonic
    from psycopg.rows import dict_row
    from railway_engine.jobs.worker import HandlerContext
    from railway_engine.evaluation.documents.jobs import publish

    _, claim, _, _ = comparison_run(seeded)
    manifest = dict(
        pages=[
            dict(
                gold=dict(
                    page_id="p", artifact_sha256=seeded["payload"]["artifact_sha"]
                )
            )
        ]
    )
    report = dict(
        rows=[
            dict(
                page_id="p", reader="structural", prediction={}, failure="TimeoutError"
            )
        ],
        labelled=1,
        target=10,
        paired=0,
        answer_path_qualified=False,
    )
    with psycopg.connect(
        seeded["dsn"], autocommit=True, row_factory=dict_row
    ) as reader:
        result = publish(
            HandlerContext(seeded["jobs"], claim),
            manifest,
            report,
            raw_root=seeded["store"].root,
            reader=reader,
            deadline=monotonic() + 10,
            cancel=lambda: False,
        )
    assert (
        result["record_count"] == 0 and result["failures"][0]["code"] == "reader_failed"
    )
    assert (
        seeded["db"]
        .execute(
            "SELECT artifact_class FROM raw.artifact WHERE sha256=%s",
            (result["artifact_sha"],),
        )
        .fetchone()[0]
        == "trace_log"
    )


def test_two_identical_writers_have_one_durable_cell(seeded):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier

    _, claim, _, _ = comparison_run(seeded)
    reading, table, _ = clone_reading(seeded, claim.run["id"])
    rows = [
        dict(
            table_id=table,
            r=1,
            c=1,
            page_no=1,
            reader="text_layer",
            text="12",
            value_norm="12",
            unit="EUR",
            bbox=None,
            bbox_norm=None,
        )
    ]
    barrier = Barrier(2)

    def writer():
        with psycopg.connect(seeded["dsn"]) as db:
            db.execute("SET ROLE doc_writer")
            barrier.wait(timeout=10)
            return db.execute(
                "SELECT doc.record_reader_cells(%s,%s,%s)",
                (claim.run["id"], reading, Jsonb(rows)),
            ).fetchone()[0]

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: writer(), range(2)))
    assert sorted(results) == [0, 1]
    assert (
        seeded["db"]
        .execute("SELECT count(*) FROM doc.reader_cell WHERE reading_id=%s", (reading,))
        .fetchone()[0]
        == 1
    )


def test_direct_cli_claim_leaves_other_queued_comparisons_untouched(seeded):
    from railway_engine.evaluation.documents.jobs import (
        claim_submitted,
        register_processors,
    )
    from railway_engine.jobs.runner import JobContext

    register_processors(seeded["jobs"])
    context = JobContext(workspace_id=seeded["workspace"], request_id=uuid4())

    def submit(digest):
        return seeded["jobs"].submit(
            "doc.compare@1",
            dict(
                gold_set_digest=digest * 64,
                left_reader_revision="fixture/1",
                right_reader_revision="fixture/2",
                page_ids=["p"],
            ),
            "scheduled",
            context=context,
        )["run_id"]

    first = submit("d")
    second = submit("e")
    claim = claim_submitted(seeded["jobs"], second)
    assert str(claim.run["id"]) == str(second)
    assert (
        seeded["db"]
        .execute("SELECT status FROM ops.run WHERE id=%s", (first,))
        .fetchone()[0]
        == "queued"
    )
    assert claim_submitted(seeded["jobs"], second) is None


def test_blind_bundle_and_return_use_registered_review_port(database, tmp_path):
    from railway_engine.review import Review
    from railway_engine.evaluation.documents.labels import bundle, intake
    from labelling.tests.conftest import example, PNG, IMAGE_SHA
    from labelling.build_pages import canonical_hash

    with psycopg.connect(database) as db:
        actor = db.execute(
            "SELECT id FROM app.user_account WHERE platform_role='admin'"
        ).fetchone()[0]
        reviewer = str(
            db.execute(
                "SELECT id FROM app.user_account WHERE platform_role='reviewer'"
            ).fetchone()[0]
        )
        workspace = db.execute(
            "SELECT id FROM app.workspace WHERE slug='team'"
        ).fetchone()[0]
        api = Review(db, actor_id=actor, workspace_id=workspace)
        image = tmp_path / "synthetic.png"
        image.write_bytes(PNG)
        gold = example("page_gold")
        gold["image_sha_view"] = IMAGE_SHA
        issued = bundle(
            dict(pages=[dict(gold=gold, image_path=str(image))]),
            reviewer,
            tmp_path / "bundle",
            review=api,
        )
        item = issued["items"][0]
        assert item["payload"]["data"]["cells"] == []
        corrected = item["payload"]["data"].copy()
        corrected.update(
            human_confirmed=True,
            confirmed_by=reviewer,
            confirmed_at="2026-11-16T00:00:00Z",
        )
        row = dict(
            item_id=item["item_id"],
            revision=1,
            label="confirmed",
            unsure_reason=None,
            related_kind=None,
            note=None,
            evidence_opened=[],
            time_spent_ms=100,
            blind=True,
            confirmation="correct",
            human_confirmed=True,
            annotation_sha256=canonical_hash(corrected),
        )
        returned = dict(
            schema_version="railway-label-return-v1",
            bundle_sha256=issued["bundle_sha256"],
            labeller=reviewer,
            exported_utc="2026-11-16T00:00:00Z",
            sessions=[
                dict(kind="pages", input_sha256=issued["bundle_sha256"], labels=[row])
            ],
            conflicts=[],
        )
        assert intake(issued, returned, {item["item_id"]: corrected})["labelled"] == 1
        result = api.as_actor(reviewer).import_return(returned)
        assert result["accepted"] == 1
