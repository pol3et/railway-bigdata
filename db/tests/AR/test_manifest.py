from datetime import datetime, UTC, timedelta
from uuid import uuid4
import pytest
import psycopg
from psycopg.types.json import Jsonb
from tests.engine.AR.fixtures import project_fixture, accept_bundle, context, next_call


def freeze(db, c, p):
    return db.execute(
        "SELECT serve.register_project_manifest(%s,%s)", (Jsonb(c), p)
    ).fetchone()[0]


def links(db, c, sha, ids):
    return db.execute(
        "SELECT agent_v.project_links(%s,%s,%s::uuid[])", (Jsonb(c), sha, ids)
    ).fetchone()[0]


def test_project_freezes_inference_and_human_reversal(db, tmp_path):
    from railway_engine.review.project.service import prepare

    f = project_fixture(db, tmp_path)
    b = prepare(f["review"], f["spec"])
    ids = b["assertion_ids"]
    c = context(db)
    sha = freeze(db, c, f["project"])
    assert {x["status"] for x in links(db, c, sha, ids)} == {"undecided"}
    assert accept_bundle(f, b["bundle"])["accepted"] == 2
    assert {x["status"] for x in links(db, c, sha, ids)} == {"undecided"}
    c2 = context(db)
    sha2 = freeze(db, c2, f["project"])
    rows = links(db, c2, sha2, ids)
    assert {x["status"] for x in rows} == {"human_accepted"}
    assert all(x["decision_id"] for x in rows)
    assert accept_bundle(f, b["bundle"], negative=True, revision=2)["accepted"] == 2
    assert links(db, c2, sha2, ids) == rows
    c3 = context(db)
    assert {x["status"] for x in links(db, c3, freeze(db, c3, f["project"]), ids)} == {
        "rejected"
    }


def test_project_snapshot_and_accepted_expansion(db, tmp_path):
    from railway_engine.review.project.service import prepare
    from railway_engine.tools.evidence.project_snapshot import freeze_project
    from railway_engine.tools.evidence.projects import project_detail

    f = project_fixture(db, tmp_path)
    b = prepare(f["review"], f["spec"])
    accept_bundle(f, b["bundle"])
    db.commit()
    c = context(db)
    db.commit()
    h = freeze_project(
        db,
        c,
        project_id=f["project"],
        expires_at=(datetime.now(UTC) + timedelta(minutes=2)).isoformat(),
    )
    detail = project_detail(db, c, h, f["project"])
    money = next(
        r["payload"]["row"] for r in detail["rows"] if r["record"]["id"] == f["amount"]
    )
    assert money["amount"] == "12.30" and money["kind"] == "contribution_reported"
    assert money["qualifiers"]["grain"] == "project"
    assert len(detail["links"]) == 2
    assert f["doc"]["passage_id"] in detail["passage_ids"]
    with pytest.raises(Exception):
        project_detail(db, c | {"task_id": str(uuid4())}, h, f["project"])


def test_unreviewed_values_and_direct_reads_are_excluded(db, tmp_path):
    from railway_engine.review.project.service import prepare

    f = project_fixture(db, tmp_path)
    b = prepare(f["review"], f["spec"])
    c = context(db)
    sha = freeze(db, c, f["project"])
    for family, ids in [
        ("records", [f["amount"], f["claim"], f["contract"]]),
        ("passages", [f["doc"]["passage_id"]]),
    ]:
        assert (
            db.execute(
                "SELECT agent_v.manifest_rows(%s,%s,%s,%s::uuid[])",
                (Jsonb(c), sha, family, ids),
            ).fetchone()[0]
            == []
        )
    with pytest.raises(psycopg.Error), db.transaction():
        links(db, c | {"task_id": str(uuid4())}, sha, b["assertion_ids"])


def test_reader_cannot_register_and_unknown_project_fails(db, tmp_path):
    f = project_fixture(db, tmp_path)
    c = context(db)
    with pytest.raises(psycopg.Error), db.transaction():
        freeze(db, c, str(uuid4()))
    with db.transaction():
        db.execute("SET LOCAL ROLE rail_record_reader")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            freeze(db, c, f["project"])


def test_kind_labels_are_valid_result_lineage(db, tmp_path):
    from railway_engine.review.project.service import prepare
    from railway_engine.db.serving import ServingStore

    f = project_fixture(db, tmp_path)
    b = prepare(f["review"], f["spec"])
    accept_bundle(f, b["bundle"])
    c = context(db)
    sha = freeze(db, c, f["project"])
    accepted = links(db, c, sha, b["assertion_ids"])
    payload = dict(
        kind="record_detail",
        normalised_args={},
        source_time_basis="captured",
        engine_version="AR-test",
        status="success",
        output=[],
        row_count=0,
        evidence_manifest_sha=sha,
    )
    inputs = [
        dict(
            output_row_key="project",
            output_column="*",
            input_record_id=x["assertion_id"],
            role="link",
            decision_id=x["decision_id"],
        )
        for x in accepted
    ]
    assert ServingStore(db).save_result(c, payload, inputs)["handle"]


def test_evidence_tools_and_source_table(db, tmp_path):
    from railway_engine.review.project.service import prepare
    from railway_engine.tools.evidence.project_snapshot import freeze_project
    from railway_engine.tools.evidence.service import EvidenceTools
    from railway_engine.tools.workspace.service import WorkspaceTools
    from railway_engine.widgets.versions import WidgetVersions
    from railway_engine.calculations.contracts import validator

    f = project_fixture(db, tmp_path)
    b = prepare(f["review"], f["spec"])
    accept_bundle(f, b["bundle"])
    db.commit()
    c = context(db)
    db.commit()
    expiry = (datetime.now(UTC) + timedelta(minutes=2)).isoformat()
    h = freeze_project(db, c, project_id=f["project"], expires_at=expiry)
    tools = EvidenceTools(db, manifest_handle=h, expires_at=expiry)
    c = next_call(db, c, "record_get", 2)
    result = tools.call("record_get", dict(record_id=f["project"], as_of=None), c)
    assert result["ok"], result
    assert result["preview_count"] <= 8
    validator("schema/result.schema.json").validate(result)
    c = next_call(db, c, "docs_read", 3)
    read = tools.call(
        "docs_read",
        dict(
            passage_id=f["doc"]["passage_id"],
            document_id=None,
            page=None,
            offset=0,
            max_chars=1500,
        ),
        c,
    )
    assert read["ok"], read
    assert read["data"]["text"] == f["doc"]["text"]
    c = next_call(db, c, "render_widget", 4)
    widget = WorkspaceTools(
        WidgetVersions(db), expires_at=expiry, manifest_handle=h
    ).call(
        "render_widget", dict(handle=result["handle"], preset="table", title=None), c
    )
    assert widget["ok"], widget


def add_names(db, f, entity, count, *, large=False):
    from tests.engine.AR.fixtures import clone_processor
    from tests.engine.AR.fixtures import FixtureWriter as CanonicalWriter

    edition, processor, evidence = db.execute(
        "SELECT rd.edition_id,rd.processor_key,r.evidence_id FROM core.record r JOIN core.reading rd ON rd.id=r.reading_id WHERE r.id=%s",
        (entity,),
    ).fetchone()
    writer = CanonicalWriter(db)
    reading = writer.start_reading(
        edition, clone_processor(db, processor), "1", uuid4().hex * 2
    )
    rows = [
        dict(
            id=str(uuid4()),
            kind="entity_name",
            lineage_key=uuid4().hex,
            evidence_id=str(evidence),
            data=dict(
                entity_id=entity,
                name=("x" * 8388609 if large else "Synthetic alias " + str(n)),
                name_kind="alias",
                language="en",
            ),
        )
        for n in range(count)
    ]
    writer.publish_reading(reading, dict(records=rows))


def test_selected_record_bound_but_unrelated_volume_is_excluded(db, tmp_path):
    f = project_fixture(db, tmp_path)
    add_names(db, f, f["contract"], 300)
    c = context(db)
    assert freeze(db, c, f["project"])
    add_names(db, f, f["project"], 257)
    c = context(db)
    with pytest.raises(psycopg.errors.ProgramLimitExceeded), db.transaction():
        freeze(db, c, f["project"])


def test_selected_byte_bound_includes_typed_values(db, tmp_path):
    from tests.engine.AR.fixtures import clone_processor
    from tests.engine.AR.fixtures import FixtureWriter as CanonicalWriter
    from railway_engine.acquisition.projects.portfolio import money
    from railway_engine.review.project.service import prepare

    f = project_fixture(db, tmp_path)
    b = prepare(f["review"], f["spec"])
    accept_bundle(f, b["bundle"])
    edition, processor, ev = db.execute(
        "SELECT rd.edition_id,rd.processor_key,r.evidence_id FROM core.record r JOIN core.reading rd ON rd.id=r.reading_id WHERE r.id=%s",
        (f["contract"],),
    ).fetchone()
    data = money(
        "1.00",
        context=f["contract"],
        grain="project",
        field="synthetic",
        kind="contribution_reported",
    )
    data["qualifiers"]["notes"] = "x" * 8388609
    writer = CanonicalWriter(db)
    reading = writer.start_reading(
        edition, clone_processor(db, processor), "1", "9" * 64
    )
    writer.publish_reading(
        reading,
        dict(
            records=[
                dict(
                    id=str(uuid4()),
                    kind="money_flow",
                    lineage_key=uuid4().hex,
                    evidence_id=str(ev),
                    data=data,
                )
            ]
        ),
    )
    c = context(db)
    with pytest.raises(psycopg.errors.ProgramLimitExceeded), db.transaction():
        freeze(db, c, f["project"])


def test_scripted_project_turn_and_reload(db, tmp_path):
    import asyncio
    from tests.engine.AR.system import exercise
    from railway_engine.review.project.service import prepare

    f = project_fixture(db, tmp_path)
    b = prepare(f["review"], f["spec"])
    accept_bundle(f, b["bundle"])
    db.commit()
    result = asyncio.run(exercise(db, f))
    assert result["events"][-1]["data"]["status"] == "completed", result["events"]
    assert result["model_calls"] == 4
    assert result["route_calls"] == 1
    assert result["display"]["claims"]
    assert any(e["type"] == "data-source" for e in result["events"])
    assert any(e["type"] == "data-coverage" for e in result["events"])


def test_unreviewed_turn_requests_review_without_factual_answer(db, tmp_path):
    import asyncio
    from tests.engine.AR.system import exercise
    from railway_engine.review.project.service import prepare

    f = project_fixture(db, tmp_path)
    prepare(f["review"], f["spec"])
    db.commit()
    result = asyncio.run(exercise(db, f))
    assert result["events"][-1]["data"]["finish_reason"] == "NO_EVIDENCE"
    assert result["model_calls"] == 1
    assert result["route_calls"] == 1
    assert not any(e["type"] == "data-widget" for e in result["events"])
    answers = [e["data"] for e in result["events"] if e["type"] == "data-answer"]
    assert answers and not answers[0]["claims"]
    assert (
        db.execute(
            "SELECT count(*) FROM conv.signal WHERE agent_run_id=%s AND name='data.link_unreviewed'",
            (result["context"]["agent_run_id"],),
        ).fetchone()[0]
        == 1
    )


@pytest.mark.parametrize("case", ["provider", "unknown", "cancel", "timeout"])
def test_stops_without_retry_or_late_work(db, tmp_path, case):
    import asyncio
    from tests.engine.AR.system import exercise
    from railway_engine.review.project.service import prepare

    f = project_fixture(db, tmp_path)
    b = prepare(f["review"], f["spec"])
    accept_bundle(f, b["bundle"])
    db.commit()
    result = asyncio.run(
        exercise(
            db,
            f,
            fault=case if case in ("provider", "unknown") else None,
            cancelled=case == "cancel",
            timeout=case == "timeout",
        )
    )
    assert result["events"][-1]["data"]["status"] in ("failed", "cancelled", "partial")
    assert result["model_calls"] == (1 if case in ("provider", "unknown") else 0)
    assert result["route_calls"] == (1 if case in ("provider", "unknown") else 0)
    assert not any(e["type"] == "data-widget" for e in result["events"])
    if case == "unknown":
        assert result["events"][-1]["data"]["budget"] == "reserved"
