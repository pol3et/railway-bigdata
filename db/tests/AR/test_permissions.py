import psycopg
import pytest
from psycopg.types.json import Jsonb
from tests.engine.AR.fixtures import project_fixture, accept_bundle, context
from railway_engine.review.project.service import prepare


def test_project_function_grants_are_narrow(db, tmp_path):
    f = project_fixture(db, tmp_path)
    b = prepare(f["review"], f["spec"])
    accept_bundle(f, b["bundle"])
    c = context(db)
    sha = db.execute(
        "SELECT serve.register_project_manifest(%s,%s)", (Jsonb(c), f["project"])
    ).fetchone()[0]
    with db.transaction():
        db.execute("SET LOCAL ROLE rail_record_reader")
        assert (
            len(
                db.execute(
                    "SELECT agent_v.project_links(%s,%s,%s::uuid[])",
                    (Jsonb(c), sha, b["assertion_ids"]),
                ).fetchone()[0]
            )
            == 2
        )
        for q in [
            "SELECT * FROM fact.claim",
            "SELECT * FROM review.verdict",
            "SELECT review.project_decision_accepted(NULL)",
        ]:
            with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
                db.execute(q)
    with db.transaction():
        db.execute("SET LOCAL ROLE rail_stats_reader")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute("SELECT agent_v.project_manifest(%s,%s)", (Jsonb(c), sha))


def test_foreign_workspace_cannot_verify_bundle(db, tmp_path):
    from uuid import uuid4
    from railway_engine.review import Review
    from railway_engine.review.project.service import verify

    f = project_fixture(db, tmp_path)
    b = prepare(f["review"], f["spec"])
    accept_bundle(f, b["bundle"])
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        verify(
            Review(db, actor_id=f["review"].actor_id, workspace_id=str(uuid4())),
            b["bundle"],
        )
