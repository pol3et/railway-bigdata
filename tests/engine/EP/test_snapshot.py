"""U3/U8/U9/U16: one existing TC task fence, stable exact source text."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4
import pytest
from psycopg import Error
from psycopg.types.json import Jsonb
from railway_engine.db.serving import ServingStore
from railway_engine.tools.evidence.snapshot import freeze, load


def context(db, conversation=None):
    now = db.execute("SELECT clock_timestamp()").fetchone()[0].isoformat()
    c = dict(
        workspace_id=str(
            db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]
        ),
        user_id=str(
            db.execute(
                "SELECT id FROM app.user_account WHERE display_name='Project owner'"
            ).fetchone()[0]
        ),
        source_asof=now,
        system_asof=now,
        idempotency_key=str(uuid4()),
        origin="chat",
    )
    store = ServingStore(db)
    c["conversation_id"] = conversation or str(
        store.create_conversation(c, "Synthetic publication")
    )
    c["task_id"] = str(uuid4())
    msg = store.append_user_message(
        c, dict(role="user", parts=[], client_request_id=str(uuid4()))
    )
    c["agent_run_id"] = store.start_run(
        c,
        dict(
            trigger_message_id=msg["id"],
            client_request_id=str(uuid4()),
            model_profile="synthetic",
            prompt_profile="evidence",
            budget_profile="standard",
            prompt_manifest_version="1",
            runtime_version="test",
        ),
    )["id"]
    return c


def frozen(db):
    c = context(db)
    db.commit()
    handle = freeze(
        db, c, expires_at=(datetime.now(UTC) + timedelta(minutes=2)).isoformat()
    )
    return c, load(db, c, handle)


def test_task_selects_only_family_members_and_reopens_original(document, db):
    first = document.publish("original")
    head = document.advance({"passages": first["passages"], "tables": first["tables"]})
    c, old = frozen(db)
    assert old["representations"]["document_manifests"] == [
        dict(document_id=document.id, sha=head)
    ]
    second = document.publish("ocr")
    document.advance({"passages": second["passages"]}, head)
    db.commit()
    from railway_engine.documents.search.service import SearchService

    service = SearchService.for_task(db, c, old["evidence_manifest_sha"], embedder=None)
    assert service.read_passage(first["ids"][0])["text"] == first["text"][0]
    c2, new = frozen(db)
    assert set(new["representations"]["passages"]) == set(second["ids"])
    assert set(old["representations"]["passages"]) == set(first["ids"])
    with db.transaction():
        db.execute("SET LOCAL ROLE rail_document_reader")
        original = db.execute(
            "SELECT agent_v.manifest_rows(%s,%s,'passages',%s::uuid[])",
            (Jsonb(c), old["evidence_manifest_sha"], [first["ids"][0]]),
        ).fetchone()[0]
        assert original[0]["text"] == first["text"][0]
        assert original[0]["bbox"] == [0, 0, 100, 50]
    for changed in (
        dict(c, task_id=str(uuid4())),
        dict(c, conversation_id=c2["conversation_id"]),
    ):
        with pytest.raises(Error), db.transaction():
            db.execute(
                "SELECT agent_v.manifest_rows(%s,%s,'passages',%s::uuid[])",
                (Jsonb(changed), old["evidence_manifest_sha"], first["ids"]),
            )


def test_unselected_representation_not_visible(document, db):
    first = document.publish("original")
    head = document.advance({"passages": first["passages"]})
    unused = document.publish("not activated")
    c, m = frozen(db)
    assert set(m["representations"]["passages"]) == set(first["ids"])
    assert not set(unused["ids"]) & set(m["representations"]["passages"])
    assert set(str(x[0]) for x in db.execute("SELECT id FROM agent_v.passages")) == set(
        first["ids"]
    )


@pytest.mark.parametrize("stored_strength", ["native_verified", "text_layer_verified"])
def test_frozen_numeric_eligibility_matches_views_after_family_replacement(
    document, db, stored_strength
):
    original = document.publish(
        "verified historical cells", table_pages=[1], numeric_strength=stored_strength
    )
    head = document.advance(
        {"passages": original["passages"], "tables": original["tables"]}
    )
    ctx, saved = frozen(db)
    table = original["table_id"]
    evidence = [cell["evidence_id"] for cell in original["numeric_cells"]]
    expected = ["text_layer_unchecked", stored_strength]
    with db.transaction():
        db.execute("SET LOCAL ROLE rail_document_reader")
        assert [
            row[0]
            for row in db.execute(
                "SELECT strength FROM agent_v.table_cells WHERE table_id=%s ORDER BY c",
                (table,),
            )
        ] == expected
        assert [
            db.execute(
                "SELECT strength FROM agent_v.evidence WHERE id=%s", (eid,)
            ).fetchone()[0]
            for eid in evidence
        ] == expected
        db.execute("RESET ROLE")
    for superseded in (False, True):
        if superseded:
            replacement = document.publish("replacement", table_pages=[1])
            document.advance(
                {"passages": replacement["passages"], "tables": replacement["tables"]},
                head,
            )
            db.commit()
            assert (
                db.execute(
                    "SELECT count(*) FROM agent_v.table_cells WHERE table_id=%s",
                    (table,),
                ).fetchone()[0]
                == 0
            )
        with db.transaction():
            db.execute("SET LOCAL ROLE rail_document_reader")
            rows = db.execute(
                "SELECT agent_v.manifest_rows(%s,%s,'evidence',%s::uuid[])",
                (Jsonb(ctx), saved["evidence_manifest_sha"], evidence),
            ).fetchone()[0]
            by_id = {row["id"]: row for row in rows}
            assert [by_id[eid]["strength"] for eid in evidence] == expected
            cells = db.execute(
                "SELECT agent_v.manifest_rows(%s,%s,'cells',%s::uuid[])",
                (Jsonb(ctx), saved["evidence_manifest_sha"], [table]),
            ).fetchone()[0]
            assert [cell["strength"] for cell in cells] == expected
            assert [cell["flags"] for cell in cells] == [["unit_unknown"], []]
            assert [cell["value_num"] for cell in cells] == ["12.5", "22.5"]
            db.execute("RESET ROLE")
        assert db.execute(
            "SELECT strength,flags FROM doc.table_cell WHERE table_id=%s ORDER BY c",
            (table,),
        ).fetchall() == [(stored_strength, ["unit_unknown"]), (stored_strength, [])]
