import pytest
import psycopg
from psycopg.types.json import Jsonb
from tests.engine.AR.fixtures import project_fixture, accept_bundle


def test_about_and_yes_round_trip(db, tmp_path):
    from railway_engine.review.project.service import prepare, verify

    f = project_fixture(db, tmp_path)
    b = prepare(f["review"], f["spec"])["bundle"]
    with pytest.raises(ValueError, match="accepted"):
        verify(f["review"], b)
    assert accept_bundle(f, b)["accepted"] == 2
    accepted = verify(f["review"], b)
    assert {x["predicate"] for x in accepted["links"]} == {"about", "funds"}
    assert len({x["decision_id"] for x in accepted["links"]}) == 2
    assert accept_bundle(f, b)["duplicate"]
    assert db.execute("SELECT count(*) FROM review.decision").fetchone()[0] == 2
    assert accept_bundle(f, b, negative=True, revision=2)["accepted"] == 2
    with pytest.raises(ValueError, match="accepted"):
        verify(f["review"], b)


def test_preparation_reuses_assertions_and_rejects_missing_endpoint(db, tmp_path):
    from railway_engine.review.project.service import prepare
    from uuid import uuid4

    f = project_fixture(db, tmp_path)
    a = prepare(f["review"], f["spec"])
    b = prepare(f["review"], f["spec"])
    assert a["assertion_ids"] == b["assertion_ids"]
    bad = f["spec"] | {
        "relations": [f["spec"]["relations"][0] | {"subject_id": str(uuid4())}]
    }
    with pytest.raises((ValueError, psycopg.Error)), db.transaction():
        prepare(f["review"], bad)


def test_reader_cannot_prepare_or_import(db, tmp_path):
    from railway_engine.review.project.service import prepare

    f = project_fixture(db, tmp_path)
    with db.transaction():
        db.execute("SET LOCAL ROLE rail_record_reader")
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            prepare(f["review"], f["spec"])


def test_overlapping_specs_reuse_one_relation(db, tmp_path):
    from railway_engine.review.project.service import prepare

    f = project_fixture(db, tmp_path)
    first = prepare(f["review"], f["spec"] | {"relations": f["spec"]["relations"][:1]})
    both = prepare(f["review"], f["spec"])
    assert set(first["assertion_ids"]) <= set(both["assertion_ids"])


@pytest.mark.parametrize("label", ["unsure", "partial", "no"])
def test_nonpositive_returns_never_admit_values(db, tmp_path, label):
    from railway_engine.review.project.service import prepare, verify
    from tests.engine.AR.fixtures import returned

    f = project_fixture(db, tmp_path)
    b = prepare(f["review"], f["spec"] | {"relations": f["spec"]["relations"][1:]})[
        "bundle"
    ]
    r = returned(b, label=label)
    assert f["review"].as_actor(f["reviewer"]).import_return(r)["accepted"] == 1
    with pytest.raises(ValueError, match="accepted"):
        verify(f["review"], b)


def test_concurrent_preparation_and_return_have_one_effect(db, tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    from railway_engine.review import Review
    from railway_engine.review.project.service import prepare, verify

    f = project_fixture(db, tmp_path)
    db.commit()

    def prepare_once(_):
        with psycopg.connect(db.info.dsn) as connection:
            review = Review(
                connection,
                actor_id=f["review"].actor_id,
                workspace_id=f["review"].workspace_id,
            )
            return prepare(review, f["spec"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(prepare_once, range(2)))
    assert first["assertion_ids"] == second["assertion_ids"]

    def accept_once(_):
        with psycopg.connect(db.info.dsn) as connection:
            review = Review(
                connection,
                actor_id=f["review"].actor_id,
                workspace_id=f["review"].workspace_id,
            )
            return accept_bundle(f | {"review": review}, first["bundle"])

    with ThreadPoolExecutor(max_workers=2) as pool:
        receipts = list(pool.map(accept_once, range(2)))
    assert sum(bool(x.get("duplicate")) for x in receipts) == 1
    assert len(verify(f["review"], first["bundle"])["links"]) == 2
