"""U9: readers cannot advance heads; actual writer capability can."""

import pytest
from psycopg import Error
from railway_engine.documents.publication.families import FamilyPublisher


def test_actual_doc_writer_publishes_and_reader_is_read_only(document, db):
    first = document.publish("original")
    with db.transaction():
        db.execute("SET LOCAL ROLE doc_writer")
        head = document.advance({"passages": first["passages"]})
    assert head
    for role in ("rail_document_reader", "rail_stats_reader", "acq_writer"):
        with pytest.raises(Error), db.transaction():
            db.execute("SET LOCAL ROLE " + role)
            db.execute(
                "SELECT doc.advance_manifest(%s,%s,%s)", (document.id, head, head)
            )
    with db.transaction():
        db.execute("SET LOCAL ROLE rail_document_reader")
        assert db.execute("SELECT count(*) FROM agent_v.passages").fetchone()[0] == 3
        with pytest.raises(Error), db.transaction():
            db.execute("SELECT * FROM doc.passage")
