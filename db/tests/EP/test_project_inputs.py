"""M4: real project review publication retains its actual verified inputs."""

from psycopg.types.json import Jsonb
from tests.engine.AR.fixtures import project_fixture, input_store
from railway_engine.review.project.service import prepare
from railway_engine.storage.manifests import ManifestStore


def test_project_inference_retains_registered_inputs_and_replays(db, tmp_path):
    f = project_fixture(db, tmp_path)
    first = prepare(f["review"], f["spec"])
    readings = db.execute(
        "SELECT DISTINCT r.id,r.input_manifest_sha FROM core.reading r JOIN core.record rec ON rec.reading_id=r.id WHERE rec.id=ANY(%s::uuid[])",
        (first["assertion_ids"],),
    ).fetchall()
    assert len(readings) == 2 and all(pin for _, pin in readings)
    parents = {
        str(x[0])
        for x in db.execute(
            "SELECT DISTINCT r.input_manifest_sha FROM core.record rec JOIN core.reading r ON r.id=rec.reading_id WHERE rec.id=ANY(%s::uuid[])",
            ([f["project"], f["claim"], f["contract"]],),
        )
    }
    retained = set()
    for _, pin in readings:
        body = db.execute(
            "SELECT body FROM raw.manifest WHERE sha256=%s", (pin,)
        ).fetchone()[0]
        assert body["recipe"]["processor_key"] == "review.project_links@1"
        assert body["recipe"]["processor_version"] == "1"
        assert body["inputs"]
        retained.update(body["parent_manifests"])
        ManifestStore(db, input_store(db)).verify(pin)
    assert parents <= retained
    assert prepare(f["review"], f["spec"])["assertion_ids"] == first["assertion_ids"]
    assert (
        db.execute(
            "SELECT count(*) FROM core.reading WHERE processor_key='review.project_links@1'"
        ).fetchone()[0]
        == 2
    )


def legacy_money(db, original):
    """Reconstruct a pre-input-manifest row; never bypass a live publisher guard."""
    from uuid import uuid4

    from tests.engine.AR.fixtures import clone_processor

    rid, record = str(uuid4()), str(uuid4())
    original_key = db.execute(
        "SELECT rd.processor_key FROM core.record r JOIN core.reading rd ON rd.id=r.reading_id WHERE r.id=%s",
        (original,),
    ).fetchone()[0]
    legacy_key = clone_processor(db, original_key)
    db.execute(
        "INSERT INTO core.reading SELECT (jsonb_populate_record(NULL::core.reading,to_jsonb(rd)||%s)).* FROM core.record r JOIN core.reading rd ON rd.id=r.reading_id WHERE r.id=%s",
        (
            Jsonb(
                dict(
                    id=rid,
                    processor_key=legacy_key,
                    config_digest=uuid4().hex * 2,
                    input_manifest_sha=None,
                )
            ),
            original,
        ),
    )
    with db.transaction():
        db.execute("SET LOCAL ROLE data_owner")
        db.execute("SELECT set_config('railway.publishing_reading',%s,true)", (rid,))
        db.execute(
            "INSERT INTO core.record SELECT (jsonb_populate_record(NULL::core.record,to_jsonb(r)||%s)).* FROM core.record r WHERE r.id=%s",
            (Jsonb(dict(id=record, reading_id=rid, lineage_key=record)), original),
        )
        db.execute(
            "INSERT INTO fact.money_flow SELECT (jsonb_populate_record(NULL::fact.money_flow,to_jsonb(m)||%s)).* FROM fact.money_flow m WHERE m.id=%s",
            (Jsonb(dict(id=record)), original),
        )
    db.execute("RESET ROLE")
    return record


def save_legacy_project(db, c, project):
    """An actual v2 saved result from #62's original immutable migration."""
    from pathlib import Path
    from railway_engine.db.serving import ServingStore
    from railway_engine.tools.evidence.capture_refs import pack

    sql = Path("db/migrations/0036b_project_manifest.sql").read_text()
    sql = sql[sql.index("CREATE FUNCTION serve.register_project_manifest") :]
    sql = sql[: sql.index("END $$;") + len("END $$;")]
    sql = sql.replace(
        "serve.register_project_manifest", "serve.legacy_project_manifest_fixture"
    )
    db.execute(sql)
    sha = db.execute(
        "SELECT serve.legacy_project_manifest_fixture(%s,%s)", (Jsonb(c), project)
    ).fetchone()[0]
    db.execute("DROP FUNCTION serve.legacy_project_manifest_fixture(jsonb,uuid)")
    body = db.execute(
        "SELECT agent_v.project_manifest(%s,%s)", (Jsonb(c), sha)
    ).fetchone()[0]
    payload = dict(
        kind="record_detail",
        normalised_args=dict(private_manifest_version=2, project_id=project),
        source_time_basis="captured",
        engine_version="legacy-project-fixture",
        status="success",
        evidence_manifest_sha=sha,
        output=[],
        row_count=0,
        columns=[],
        coverage={},
        warnings=[],
        catalog_refs=[],
        render_tables=dict(
            manifest=body,
            task_id=c["task_id"],
            evidence_manifest_sha=sha,
            catalogue_snapshot={},
            capture_details=pack([]),
        ),
    )
    return ServingStore(db).save_result(c, payload, [])["handle"]


def test_project_new_tasks_select_corrected_family_but_old_citations_reopen(
    db, tmp_path
):
    from uuid import uuid4
    from datetime import datetime, UTC, timedelta
    from tests.engine.AR.fixtures import (
        accept_bundle,
        context,
        FixtureWriter,
        clone_processor,
    )
    from railway_engine.tools.evidence.project_snapshot import freeze_project
    from railway_engine.tools.evidence.projects import project_detail
    from railway_engine.tools.evidence.snapshot import load

    f = project_fixture(db, tmp_path)
    prepared = prepare(f["review"], f["spec"])
    accept_bundle(f, prepared["bundle"])
    unproven = legacy_money(db, f["amount"])
    old_context = context(db)
    handle = save_legacy_project(db, old_context, f["project"])
    old_detail = project_detail(db, old_context, handle, f["project"])
    assert unproven in {r["record"]["id"] for r in old_detail["rows"]}
    # A new claims family explicitly replaces the old claim, preserving exact source text.
    edition, key = db.execute(
        "SELECT rd.edition_id,rd.processor_key FROM core.record r JOIN core.reading rd ON rd.id=r.reading_id WHERE r.id=%s",
        (f["claim"],),
    ).fetchone()
    claim = str(uuid4())
    writer = FixtureWriter(db)
    reading = writer.start_reading(
        edition, clone_processor(db, key), "2", uuid4().hex * 2
    )
    writer.publish_reading(
        reading,
        dict(
            records=[
                dict(
                    id=claim,
                    kind="claim",
                    lineage_key=claim,
                    evidence_id=f["doc"]["evidence_id"],
                    data=dict(
                        passage_id=f["doc"]["passage_id"],
                        modality="assertion",
                        polarity="positive",
                        quote_exact=f["doc"]["text"],
                        quote_prefix="",
                        quote_suffix="",
                        quote_verified=True,
                    ),
                )
            ]
        ),
    )
    head = db.execute(
        "SELECT generation_manifest_sha FROM doc.document WHERE id=%s",
        (f["doc"]["document_id"],),
    ).fetchone()[0]
    spec = f["spec"] | dict(
        relations=[f["spec"]["relations"][0] | dict(subject_id=claim)]
    )
    accept_bundle(f, prepare(f["review"], spec)["bundle"])
    new_context = context(db)
    db.commit()
    current = freeze_project(
        db,
        new_context,
        project_id=f["project"],
        expires_at=(datetime.now(UTC) + timedelta(minutes=5)).isoformat(),
    )
    detail = project_detail(db, new_context, current, f["project"])
    ids = {r["record"]["id"] for r in detail["rows"]}
    assert claim in ids and f["claim"] not in ids
    assert f["amount"] in ids and unproven not in ids
    manifest = load(db, new_context, current)
    reps = manifest["representations"]
    assert (
        dict(document_id=f["doc"]["document_id"], sha=head)
        in reps["document_manifests"]
    )
    assert reps["input_manifests"]
    assert project_detail(db, old_context, handle, f["project"]) == old_detail
    saved = load(db, old_context, handle)
    citation = db.execute(
        "SELECT agent_v.manifest_rows(%s,%s,'records',%s::uuid[])",
        (Jsonb(old_context), saved["evidence_manifest_sha"], [unproven]),
    ).fetchone()[0]
    assert citation[0]["data"]["amount"] == "12.30"


def test_project_publisher_uses_writer_ports_and_refuses_unproven_endpoint(
    db, tmp_path
):
    import psycopg
    import pytest
    from railway_engine.db.time import CanonicalWriter
    from railway_engine.review.project.service import publish_candidates

    f = project_fixture(db, tmp_path)
    with db.transaction():
        db.execute("SET LOCAL ROLE acq_writer")
        ids = publish_candidates(CanonicalWriter(db), f["spec"])
        assert len(ids) == 2
    db.execute("RESET ROLE")
    unproven = legacy_money(db, f["amount"])
    spec = f["spec"] | dict(
        relations=[f["spec"]["relations"][1] | dict(subject_id=unproven)]
    )
    with (
        pytest.raises(psycopg.Error, match="published endpoints required"),
        db.transaction(),
    ):
        publish_candidates(CanonicalWriter(db), spec)
