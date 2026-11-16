"""BG/SS boundary: scoped preparation and admission share occurrence eligibility."""

import pytest
from psycopg.types.json import Jsonb

from .support import fixture_inputs


def assert_selection(db, consumer, value, fetch_id, *, reading_id=None,
                     source_at=None, system_at=None):
    now = db.execute("SELECT clock_timestamp() AS at").fetchone()["at"]
    source_at, system_at = source_at or now, system_at or now
    series = db.execute(
        """SELECT id FROM stats.series
        WHERE dimensions->>'geo'='AT' AND dimensions->>'unit'='MIO_PKM'"""
    ).fetchone()["id"]
    global_candidates = db.execute(
        "SELECT agent_v.manifest_candidates('statistics',%s,%s) AS body",
        (source_at, system_at),
    ).fetchone()["body"]
    rows = db.execute(
        """SELECT cap.*,o.period_key,o.value_num FROM
        jsonb_to_recordset(%s) cap(record_id uuid,reading_id uuid,fetch_id uuid)
        JOIN stats.observation o ON o.id=cap.record_id WHERE o.series_id=%s""",
        (Jsonb(global_candidates["captures"]), series),
    ).fetchall()
    target = next(row for row in rows if row["period_key"] == "2010")
    assert target["value_num"] == value
    assert str(target["fetch_id"]) == str(fetch_id)
    if reading_id is not None:
        assert target["reading_id"] == reading_id
    captures = [
        {key: str(row[key]) for key in ("record_id", "reading_id", "fetch_id")}
        for row in rows
    ]
    if consumer == "preparation":
        selected = db.execute(
            """SELECT observation_id::text AS record_id,reading_id::text,fetch_id::text
            FROM serve._statistics_memberships(ARRAY[%s]::uuid[],%s,%s)
            WHERE state='present'""",
            (series, source_at, system_at),
        ).fetchall()
        assert sorted(selected, key=lambda c: c["record_id"]) == sorted(
            captures, key=lambda c: c["record_id"]
        )
    else:
        body = {
            "readings": sorted({cap["reading_id"] for cap in captures}),
            "captures": captures,
            "representations": {"records": [cap["record_id"] for cap in captures]},
        }
        selected = db.execute(
            "SELECT serve._manifest_selected_candidates(%s,%s,%s) AS body",
            (Jsonb(body), source_at, system_at),
        ).fetchone()["body"]
        assert selected == body
    return target["reading_id"]


@pytest.mark.parametrize("consumer", ["preparation", "registration"])
def test_scoped_candidates_match_sealed_pending_and_returning_groups(chain, db, consumer):
    chain.start("A")
    first = chain.finish()
    reading_a = assert_selection(db, consumer, 10263, first["data"]["fetch_id"])
    chain.start("AA")
    repeated = chain.finish()
    assert_selection(db, consumer, 10263, repeated["data"]["fetch_id"], reading_id=reading_a)
    chain.start("B")
    second = chain.finish(fixture_inputs(revision=True))
    reading_b = assert_selection(db, consumer, 10264, second["data"]["fetch_id"])

    chain.start("return-A")
    inputs = fixture_inputs()
    returning = chain.fetch("rail_pa_total:data", inputs["data"])
    pending_at = db.execute("SELECT clock_timestamp() AS at").fetchone()["at"]
    assert_selection(db, consumer, 10264, second["data"]["fetch_id"], reading_id=reading_b)
    chain.fetch("eurostat:toc", inputs["toc"])
    assert_selection(db, consumer, 10264, second["data"]["fetch_id"], reading_id=reading_b)
    chain.fetch("rail_pa_total:structure", inputs["structure"])
    chain.settle()
    assert_selection(db, consumer, 10263, returning["fetch_id"], reading_id=reading_a)
    # Later sealing must not make this occurrence visible at the pending cutoff.
    assert_selection(db, consumer, 10264, second["data"]["fetch_id"],
                     reading_id=reading_b, system_at=pending_at)


@pytest.mark.parametrize("consumer", ["preparation", "registration"])
def test_scoped_candidates_match_group_recipe_history_and_legacy(chain, db, consumer):
    chain.start("metadata-A")
    first = chain.finish()
    reading_a = assert_selection(db, consumer, 10263, first["data"]["fetch_id"])
    first_at = db.execute("SELECT clock_timestamp() AS at").fetchone()["at"]
    chain.start("metadata-B")
    inputs = fixture_inputs()
    inputs["structure"] = inputs["structure"].replace(
        b"<Structure ", b'<Structure revision="synthetic-B" '
    )
    second = chain.finish(inputs)
    reading_b = assert_selection(db, consumer, 10263, second["data"]["fetch_id"])
    assert reading_a != reading_b
    # A newer recipe for the same edition cannot suppress the old group's recipe.
    assert_selection(db, consumer, 10263, first["data"]["fetch_id"],
                     reading_id=reading_a, source_at=first_at)
    assert_selection(db, consumer, 10263, first["data"]["fetch_id"],
                     reading_id=reading_a, system_at=first_at)

    legacy = db.execute(
        """INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,
        capture_kind,outcome,artifact_sha,captured_at)
        SELECT source_id,request_key,requested_uri,request,'manual','local_import',
        'unchanged',artifact_sha,clock_timestamp() FROM raw.fetch WHERE id=%s
        RETURNING id""",
        (first["data"]["fetch_id"],),
    ).fetchone()["id"]
    # Ungrouped occurrences still use the edition's latest published recipe.
    assert_selection(db, consumer, 10263, legacy, reading_id=reading_b)
