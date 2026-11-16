"""U7/U12/U13: real cleanup lock race and rollback around pointer activation."""

import psycopg
import pytest
from railway_engine.storage import Storage


def test_cleanup_cannot_cross_inflight_publication(document, db, database):
    first = document.publish("original")
    head = document.advance({"passages": first["passages"]})
    db.commit()
    second = document.publish("new")
    nexthead = document.advance({"passages": second["passages"]}, head)
    with psycopg.connect(database, autocommit=True) as other:
        other.execute("SET lock_timeout='100ms'")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            other.execute(
                "SELECT raw.storage_cleanup_gate(%s)", (document.inputs.data,)
            )
    db.commit()
    assert (
        document.manifest(nexthead)["families"]["passages"]
        != document.manifest(head)["families"]["passages"]
    )
    assert db.execute(
        "SELECT raw.storage_required(%s)", (document.inputs.data,)
    ).fetchone()[0]


def test_failure_after_pointer_change_rolls_back(document, db):
    first = document.publish("original")
    head = document.advance({"passages": first["passages"]})
    with pytest.raises(TimeoutError), db.transaction():
        second = document.publish("cancelled")
        document.advance({"passages": second["passages"]}, head)
        raise TimeoutError("Synthetic publication deadline expired")
    assert (
        db.execute(
            "SELECT generation_manifest_sha FROM doc.document WHERE id=%s",
            (document.id,),
        ).fetchone()[0]
        == head
    )
