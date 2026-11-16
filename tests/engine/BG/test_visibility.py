"""K7/K8: eligibility precedes latest occurrence selection."""

from .support import fixture_inputs, visible, freeze


def test_u21_u23_return_to_a_waits_and_task_stays_frozen(chain, db):
    for window, revision in [("A", False), ("AA", False), ("B", True)]:
        chain.start(window)
        chain.finish(fixture_inputs(revision=revision))
    assert visible(db)[0]["value_num"] == 10264
    assert db.execute("SELECT count(*) AS n FROM core.reading").fetchone()["n"] == 2
    chain.start("return-A")
    inputs = fixture_inputs()
    data = chain.fetch("rail_pa_total:data", inputs["data"])
    assert visible(db)[0]["value_num"] == 10264
    context, sha, body = freeze(db)
    old = visible(db)
    chain.fetch("eurostat:toc", inputs["toc"])
    assert visible(db) == old
    chain.fetch("rail_pa_total:structure", inputs["structure"])
    chain.settle()
    current = visible(db)
    assert [int(v["value_num"]) for v in current] == [10263, 7710]
    assert all(str(v["fetch_id"]) == data["fetch_id"] for v in current)
    assert db.execute("SELECT count(*) AS n FROM core.reading").fetchone()["n"] == 2
    stored = db.execute(
        "SELECT body FROM serve.evidence_manifest WHERE sha=%s", (sha,)
    ).fetchone()["body"]
    assert stored == body
    from psycopg.types.json import Jsonb

    values = db.execute(
        "SELECT agent_v.manifest_rows(%s,%s,'records',%s) AS rows",
        (Jsonb(context), sha, [v["id"] for v in old]),
    ).fetchone()["rows"]
    assert sorted(v["data"]["value_num"] for v in values) == ["10264", "7710"]
    with db.transaction():
        db.execute("SET LOCAL ROLE rail_stats_reader")
        assert (
            len(
                db.execute(
                    "SELECT * FROM agent_v.observation_occurrences(clock_timestamp(),clock_timestamp())"
                ).fetchall()
            )
            > 0
        )


def test_u22_metadata_revision_has_separate_identity_and_occurrence(chain, db):
    chain.start("metadata-A")
    first = chain.finish()
    original = chain.group()["input_manifest_sha"]
    reading = visible(db)[0]["reading_id"]
    chain.start("metadata-B")
    inputs = fixture_inputs()
    inputs["structure"] = inputs["structure"].replace(
        b"<Structure ", b'<Structure revision="synthetic-B" '
    )
    second = chain.finish(inputs)
    assert chain.group()["input_manifest_sha"] != original
    assert visible(db)[0]["reading_id"] != reading
    historic = visible(db, at=first["data"]["handoff"]["captured_at"])
    assert historic[0]["reading_id"] == reading
    assert db.execute("SELECT count(*) AS n FROM core.reading").fetchone()["n"] == 2


def test_u23_legacy_ungrouped_capture_still_readable(chain, db):
    chain.start("legacy-base")
    first = chain.finish()
    chain.start("legacy-B")
    chain.finish(fixture_inputs(revision=True))
    db.execute(
        """INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha,captured_at)
        SELECT source_id,request_key,requested_uri,request,'manual','local_import','unchanged',artifact_sha,clock_timestamp()
        FROM raw.fetch WHERE id=%s""",
        (first["data"]["fetch_id"],),
    )
    assert visible(db)[0]["value_num"] == 10263
