"""Synthetic PostgreSQL assignment/intake evidence, never teammate returns."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Barrier
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

from infra.containers.test_support import migrated_test_database
from labelling.build_pages import canonical_hash
from railway_engine.evaluation.documents.labels import bundle, intake
from railway_engine.evaluation.documents.preparation import validate_selection
from railway_engine.review import Review
from tests.engine.ED.test_preparation import selection  # noqa: F401


@pytest.fixture(scope="module")
def database():
    with migrated_test_database(
        None, "postgresql://postgres@localhost:55430/postgres"
    ) as dsn:
        yield dsn


@pytest.fixture
def issued(database, tmp_path):
    from labelling.tests.conftest import IMAGE_SHA, PNG, example

    with psycopg.connect(database) as db:
        issuer = db.execute(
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
        image = tmp_path / "synthetic.png"
        image.write_bytes(PNG)
        gold = example("page_gold")
        gold.update(page_id="synthetic-" + uuid4().hex, image_sha_view=IMAGE_SHA)
        db.execute("SET ROLE review_writer")
        api = Review(db, actor_id=issuer, workspace_id=workspace)
        assignment = bundle(
            {"pages": [{"gold": gold, "image_path": str(image)}]},
            reviewer,
            tmp_path / "bundle",
            review=api,
        )
    item = assignment["items"][0]
    annotation = deepcopy(item["payload"]["data"])
    annotation.update(
        human_confirmed=True, confirmed_by=reviewer, confirmed_at="2026-11-16T00:00:00Z"
    )
    row = {
        "item_id": item["item_id"],
        "revision": item["revision"],
        "label": "confirmed",
        "unsure_reason": None,
        "related_kind": None,
        "note": "Synthetic test only",
        "evidence_opened": [],
        "time_spent_ms": 100,
        "blind": True,
        "confirmation": "correct",
        "human_confirmed": True,
        "annotation_sha256": canonical_hash(annotation),
    }
    returned = {
        "schema_version": "railway-label-return-v1",
        "bundle_sha256": assignment["bundle_sha256"],
        "labeller": reviewer,
        "exported_utc": "2026-11-16T00:00:00Z",
        "sessions": [
            {
                "kind": "pages",
                "input_sha256": assignment["bundle_sha256"],
                "labels": [row],
            }
        ],
        "conflicts": [],
    }
    return (
        assignment,
        returned,
        {item["item_id"]: annotation},
        str(workspace),
        str(issuer),
    )


def import_return(dsn, issued, returned=None, actor=None, barrier=None):
    assignment, original, _, workspace, _ = issued
    with psycopg.connect(dsn) as db:
        db.execute("SET ROLE review_writer")
        if barrier:
            barrier.wait(timeout=10)
        return Review(
            db, actor_id=actor or assignment["assignee"], workspace_id=workspace
        ).import_return(returned or original)


def test_u5_exact_intake_and_u6_concurrent_duplicate(database, issued):
    assignment, returned, pages, _, _ = issued
    accepted = intake(assignment, returned, pages)
    assert accepted["labelled"] == accepted["target"] == 1
    assert intake(assignment, returned, pages, existing=accepted) == accepted
    barrier = Barrier(2)
    with ThreadPoolExecutor(max_workers=2) as workers:
        results = list(
            workers.map(
                lambda _: import_return(database, issued, barrier=barrier), range(2)
            )
        )
    assert sorted(r["duplicate"] for r in results) == [False, True]
    assert all(r["accepted"] == 1 and r["rejected"] == 0 for r in results)
    with psycopg.connect(database) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM review.verdict WHERE item_id=%s",
                (assignment["items"][0]["item_id"],),
            ).fetchone()[0]
            == 1
        )
        assert (
            db.execute(
                "SELECT count(*) FROM review.decision WHERE item_id=%s",
                (assignment["items"][0]["item_id"],),
            ).fetchone()[0]
            == 1
        )


def test_u7_wrong_assignee_and_changed_duplicate(database, issued):
    assignment, returned, pages, _, issuer = issued
    accepted = intake(assignment, returned, pages)
    with pytest.raises(ValueError, match="assignment"):
        import_return(database, issued, actor=issuer)
    assert import_return(database, issued)["accepted"] == 1
    changed = deepcopy(returned)
    changed["sessions"][0]["labels"][0]["note"] = "Changed same revision"
    with pytest.raises(ValueError, match="changed duplicate"):
        intake(assignment, changed, pages, existing=accepted)
    result = import_return(database, issued, changed)
    assert result["accepted"] == 0 and result["conflicting"] == 1
    with psycopg.connect(database) as db:
        assert (
            db.execute(
                "SELECT count(*) FROM review.verdict WHERE item_id=%s",
                (assignment["items"][0]["item_id"],),
            ).fetchone()[0]
            == 1
        )


def test_u8_partial_unsure_and_missing_annotation_preserve_denominator(
    database, issued
):
    assignment, returned, pages, _, _ = issued
    partial = deepcopy(returned)
    partial["sessions"][0]["labels"] = []
    with pytest.raises(ValueError, match="non-empty"):
        intake(assignment, partial, {})
    from labelling.tests.conftest import reseal

    larger = deepcopy(assignment)
    other = deepcopy(larger["items"][0])
    other["item_id"] = str(uuid4())
    other["payload"]["data"]["page_id"] += "-second"
    larger["items"].append(other)
    larger = reseal(larger)
    partial = deepcopy(returned)
    partial["bundle_sha256"] = larger["bundle_sha256"]
    partial["sessions"][0]["input_sha256"] = larger["bundle_sha256"]
    result = intake(larger, partial, pages)
    assert result["labelled"] == 1 and result["target"] == 2
    with pytest.raises(ValueError, match="payload required"):
        intake(assignment, returned, {})
    unsure = deepcopy(returned)
    unsure["sessions"][0]["labels"][0].update(
        label="unsure",
        confirmation="unsure",
        human_confirmed=False,
        unsure_reason="unreadable",
    )
    assert intake(assignment, unsure, pages)["confirmed_pages"] == []


def test_selection_queries_actual_registered_capture(database, selection):  # noqa: F811
    value, registry, storage = selection
    with psycopg.connect(database) as db:
        source = db.execute(
            "INSERT INTO raw.source(source_key,publisher_label,kind) VALUES (%s,'Synthetic selection','document') RETURNING id",
            (uuid4().hex,),
        ).fetchone()[0]
        for sha, row in sorted(
            registry.artifacts.items(),
            key=lambda pair: pair[1]["source_artifact_sha"] is not None,
        ):
            db.execute(
                """INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,durability,source_id,retention_class,source_artifact_sha)
                VALUES (%s,%s,%s,%s,%s,'original',%s,'original',%s)""",
                (
                    sha,
                    row["byte_count"],
                    row["media_type"],
                    row["storage_key"],
                    row["artifact_class"],
                    source,
                    row["source_artifact_sha"],
                ),
            )
        for sha, url, at in registry.fetches:
            db.execute(
                "INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at) VALUES (%s,%s,%s,%s,'manual','http','new_bytes',%s,%s)",
                (source, url, url, Jsonb({}), sha, at),
            )
        assert validate_selection(value, connection=db, storage=storage)[
            "ready_for_assignment"
        ]
        value["pages"][0]["captured_at"] = "2000-01-01T00:00:00Z"
        result = validate_selection(value, connection=db, storage=storage)
        assert not result["ready_for_assignment"]
        assert {"slot": "DE1", "reason": "capture_not_registered"} in result[
            "unresolved"
        ]


from tests.engine.Q.conftest import make_draft  # noqa: F401
from tests.engine.Q.test_enrichment import config, seeded  # noqa: F401


def test_terminal_trace_is_checked_again_through_a_fresh_connection(seeded):  # noqa: F811
    import io

    from db.tests.ED.test_permissions import comparison_run
    from railway_engine.evaluation.documents.reporting import verify_terminal

    _, claim, _, _ = comparison_run(seeded)
    artifact = seeded["store"].put(
        io.BytesIO(b'{"synthetic":true}'),
        {
            "source_id": str(
                seeded["db"]
                .execute(
                    "SELECT source_id FROM raw.artifact WHERE sha256=%s",
                    (seeded["payload"]["artifact_sha"],),
                )
                .fetchone()[0]
            ),
            "artifact_class": "trace_log",
            "durability": "unique_derived",
            "retention_class": "unique_derived",
            "source_artifact_sha": None,
            "run_id": str(claim.run["id"]),
            "media_type": "application/json",
        },
    )
    result = {
        "artifact_sha": artifact["sha256"],
        "byte_count": 18,
        "record_count": 0,
        "upstream_version": "document-quality/1",
        "reading_id": None,
        "output_ids": [],
        "counters": {},
        "failures": [],
    }
    with psycopg.connect(seeded["dsn"]) as fresh:
        assert not verify_terminal(fresh, result)["terminal_verified"]
    seeded["jobs"].complete(claim, result)
    with psycopg.connect(seeded["dsn"]) as fresh:
        receipt = verify_terminal(fresh, result)
    assert receipt["terminal_verified"] and receipt["run_id"] == str(claim.run["id"])
    with psycopg.connect(seeded["dsn"]) as fresh:
        assert not verify_terminal(fresh, {**result, "record_count": 1})["terminal_verified"]
    changed = {**result, "output_ids": [str(uuid4())]}
    with psycopg.connect(seeded["dsn"]) as fresh:
        assert not verify_terminal(fresh, changed)["terminal_verified"]
