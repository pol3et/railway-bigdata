"""Catch unsafe acceptance, stale intake, payload substitution and held-out leakage."""

import copy
import json
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb


def item(review, pair):
    api, _ = review
    return api.create_item(
        "match.contract_implements_project",
        pair["payload"],
        subject_record_id=pair["subject"],
    )


def bundle(review, pair, **kw):
    api, reviewer = review
    iid = item(review, pair)
    return api.bundle([iid], assignee=reviewer, mode="blind", **kw)


def returned(b, label="no", revision=1, confirmed=True):
    return {
        "schema_version": "railway-label-return-v1",
        "bundle_sha256": b["bundle_sha256"],
        "labeller": b["assignee"],
        "exported_utc": "2026-11-17T12:00:00Z",
        "sessions": [
            {
                "kind": b["items"][0]["payload"]["kind"],
                "input_sha256": b["bundle_sha256"],
                "labels": [
                    {
                        "item_id": b["items"][0]["item_id"],
                        "revision": revision,
                        "label": label,
                        "unsure_reason": None,
                        "related_kind": None,
                        "note": "Synthetic review",
                        "evidence_opened": [],
                        "time_spent_ms": 1200,
                        "blind": b["mode"] == "blind",
                        "confirmation": "correct",
                        "human_confirmed": confirmed,
                    }
                ],
            }
        ],
        "conflicts": [],
    }


def test_problem_is_retained(review, pair):
    api, user = review
    b = bundle(review, pair)
    value = returned(b)
    value['sessions'][0]['labels'][0]['problem'] = 'Synthetic task problem'
    result = api.as_actor(user).import_return(value)
    assert result['accepted'] == 1
    row = api.db.execute("SELECT sub_labels#>>'{return_row,problem}' FROM review.verdict WHERE item_id=%s",
                         (b['items'][0]['item_id'],)).fetchone()
    assert row[0] == 'Synthetic task problem'


def intake(review, b, **kw):
    api, user = review
    return api.as_actor(user).import_return(returned(b, **kw))


def test_proposal_with_bands_off_stays_undecided(review, pair, db):
    api, _ = review
    iid = item(review, pair)
    result = api.propose_identifier(iid)
    assert result["label"] == "yes" and result["probability"] is None
    assert db.execute("SELECT count(*) FROM review.decision").fetchone()[0] == 0
    assert (
        db.execute(
            "SELECT status FROM fact.link_status_at(clock_timestamp()) WHERE assertion_id=%s",
            (pair["subject"],),
        ).fetchone()[0]
        == "undecided"
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("scheme", "other"),
        ("namespace", "other"),
        ("value", "synthetic-1"),
        ("assignment_status", "disputed"),
    ],
)
def test_identifier_proposes_only_compatible_exact_ids(review, pair, db, field, value):
    # Same-looking source labels cannot override incompatible acquired identifiers.
    from .conftest import publish_pair

    api, _ = review
    different = publish_pair(db, right_identifier={field: value})
    iid = item(review, different)
    assert api.propose_identifier(iid)["label"] == "abstain"


def test_no_contract_link_then_reversal_appends(review, pair, db):
    b = bundle(review, pair)
    assert intake(review, b)["accepted"] == 1
    first = db.execute("SELECT id FROM review.decision").fetchone()[0]
    assert (
        db.execute(
            "SELECT status FROM fact.link_status_at(clock_timestamp()) WHERE assertion_id=%s",
            (pair["subject"],),
        ).fetchone()[0]
        == "rejected"
    )
    assert intake(review, b, label="yes", revision=2)["accepted"] == 1
    rows = db.execute(
        "SELECT basis,reverses_decision_id,effect_record_id FROM review.decision ORDER BY decided_at,id"
    ).fetchall()
    assert len(rows) == 2 and rows[1] == (
        "reversal",
        first,
        __import__("uuid").UUID(pair["subject"]),
    )
    assert db.execute("SELECT count(*) FROM fact.assertion").fetchone()[0] == 1
    assert (
        db.execute(
            "SELECT number_eligible FROM agent_v.assertions WHERE id=%s",
            (pair["subject"],),
        ).fetchone()[0]
        is True
    )


def test_bundle_reimport_noop(review, pair, db):
    b = bundle(review, pair)
    assert intake(review, b)["accepted"] == 1
    assert intake(review, b)["duplicate"] is True
    assert db.execute("SELECT count(*) FROM review.verdict").fetchone()[0] == 1
    assert db.execute("SELECT count(*) FROM review.decision").fetchone()[0] == 1


def test_changed_bundle_hash_rejected(review, pair):
    api, user = review
    b = bundle(review, pair)
    r = returned(b)
    r["bundle_sha256"] = "f" * 64
    with pytest.raises(ValueError, match="issued bundle"):
        api.as_actor(user).import_return(r)
    changed = copy.deepcopy(b)
    changed["items"][0]["payload"]["data"]["subject_label"] = "changed"
    with pytest.raises(ValueError, match="hash"):
        api.verify_bundle(changed)


def test_prompt_builder_cannot_read_heldout(db):
    db.execute("SET LOCAL ROLE rail_prompt_builder")
    assert db.execute("SELECT * FROM eval.dev_cases").fetchall() == []
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute("SELECT * FROM eval.case_pool")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute("SELECT * FROM review.item")


def test_exposed_dev_case_cannot_become_gold(review):
    api, _ = review
    c = case_payload()
    api.register_case(c)
    api.expose_case(c["case_id"], 1, "prompt_manifest", "synthetic-prompt")
    c.update(
        pool="golden_core",
        case_version=2,
        frozen_version="test-1",
        human_confirmed=True,
        confirmed_by=review[1],
        confirmed_at="2026-11-17T12:00:00Z",
    )
    with pytest.raises((ValueError, psycopg.Error), match="expos"):
        api.register_case(c)


def test_human_confirmation_required(review, pair, db):
    b = bundle(review, pair)
    report = intake(review, b, confirmed=False)
    assert report["rejected"] == 1 and report["accepted"] == 0
    assert db.execute("SELECT count(*) FROM review.decision").fetchone()[0] == 0


@pytest.mark.parametrize("label,status", [("unsure", "unsure"), ("partial", "partial")])
def test_uncertain_labels_never_become_numeric_links(review, pair, db, label, status):
    _api, _user = review
    if label == "partial":
        # Contract links have no partial option: keep their label space closed.
        b = bundle(review, pair)
        assert intake(review, b, label=label)["rejected"] == 1
        return
    b = bundle(review, pair)
    assert intake(review, b, label=label)["accepted"] == 1
    assert db.execute(
        "SELECT status,number_eligible FROM agent_v.assertions WHERE id=%s",
        (pair["subject"],),
    ).fetchone() == (status, False)


def test_bad_rows_counted_and_revision_conflicts_are_not_overwritten(review, pair, db):
    b = bundle(review, pair)
    assert intake(review, b)["accepted"] == 1
    result = intake(review, b, label="yes")
    assert result["conflicting"] == 1 and result["accepted"] == 0
    assert db.execute("SELECT label FROM review.decision").fetchone()[0] == "no"
    r = returned(b, revision=2)
    r["sessions"][0]["labels"][0]["item_id"] = str(uuid4())
    assert review[0].as_actor(review[1]).import_return(r)["rejected"] == 1


def test_assignment_and_blind_mode_enforced(review, pair):
    api, _ = review
    b = bundle(review, pair)
    with pytest.raises(ValueError, match="assignment"):
        api.import_return(returned(b))
    r = returned(b)
    r["sessions"][0]["labels"][0]["blind"] = False
    assert api.as_actor(review[1]).import_return(r)["rejected"] == 1


def test_disagreeing_reviewers_create_adjudication(review, pair, db):
    api, _user = review
    b = bundle(review, pair)
    assert intake(review, b)["accepted"] == 1
    other = str(
        db.execute(
            "INSERT INTO app.user_account(display_name,platform_role) VALUES ('Synthetic second','reviewer') RETURNING id"
        ).fetchone()[0]
    )
    second = api.bundle([b["items"][0]["item_id"]], assignee=other, mode="blind")
    result = api.as_actor(other).import_return(returned(second, label="yes"))
    assert result["conflicting"] == 1
    assert db.execute("SELECT count(*) FROM review.decision").fetchone()[0] == 1
    assert (
        db.execute(
            "SELECT count(*) FROM review.item WHERE subject_refs ? 'adjudication_of'"
        ).fetchone()[0]
        == 1
    )


def test_demand_item_uses_final_signal_and_is_idempotent(review, pair, db):
    api, _ = review
    iid = api.request_review(pair["subject"])
    assert api.request_review(pair["subject"]) == iid
    assert db.execute(
        "SELECT origin,priority,subject_refs->>'signal' FROM review.item WHERE id=%s",
        (iid,),
    ).fetchone() == ("demand", 100, "data.link_unreviewed")


def test_review_role_cannot_bypass_writers(review, pair, db):
    item(review, pair)
    db.execute("SET LOCAL ROLE review_writer")
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute(
            "INSERT INTO review.decision(item_id,basis,label,decided_by_user_id) SELECT id,'human','yes',(SELECT id FROM app.user_account LIMIT 1) FROM review.item"
        )
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute("UPDATE review.item SET priority=0")


def case_payload():
    from pathlib import Path

    examples = json.loads(
        (
            Path(__file__).resolve().parents[3] / "contracts/examples/manifest.json"
        ).read_text()
    )["examples"]
    c = copy.deepcopy(
        next(
            x["instance"]
            for x in examples
            if x["schema"] == "schema/golden-case.schema.json" and x["valid"]
        )
    )
    c.update(
        case_id="synthetic-" + uuid4().hex,
        pool="dev",
        case_version=1,
        frozen_version=None,
        human_confirmed=False,
        confirmed_by=None,
        confirmed_at=None,
    )
    return c


def test_gold_requires_persisted_verdict_not_self_claimed_confirmation(review):
    api, user = review
    c = case_payload()
    c.update(
        pool="golden_core",
        frozen_version="test-1",
        human_confirmed=True,
        confirmed_by=user,
        confirmed_at="2026-11-17T12:00:00Z",
    )
    with pytest.raises((ValueError, psycopg.Error), match="verdict|confirmation"):
        api.register_case(c)


def test_real_review_role_round_trip_and_decisions_append_only(review, pair, db):
    api, _user = review
    db.execute("SET LOCAL ROLE review_writer")
    b = bundle(review, pair)
    assert api.propose_identifier(b["items"][0]["item_id"])["label"] == "yes"
    assert intake(review, b)["accepted"] == 1
    db.execute("RESET ROLE")
    for table in ("review.decision", "review.verdict", "fact.assertion"):
        with pytest.raises(psycopg.Error), db.transaction():
            db.execute(f"DELETE FROM {table}")


def test_bundle_publication_rolls_back_on_disconnect(database_url):
    from railway_engine.review import Review

    conn = psycopg.connect(database_url)
    owner, workspace = conn.execute(
        "SELECT u.id,w.id FROM app.user_account u CROSS JOIN app.workspace w WHERE u.platform_role='admin' AND w.slug='team'"
    ).fetchone()
    api = Review(conn, actor_id=owner, workspace_id=workspace)
    c = case_payload()
    iid = api.create_item("label.case", {"kind": "cases", "data": c})
    b = api.bundle([iid], assignee=str(owner), mode="blind")
    conn.close()  # Killed before commit: neither bundle nor audit manifest survives.
    with psycopg.connect(database_url) as check:
        assert (
            check.execute(
                "SELECT count(*) FROM review.bundle WHERE id=%s", (b["bundle_id"],)
            ).fetchone()[0]
            == 0
        )
        assert (
            check.execute(
                "SELECT count(*) FROM ops.admin_action WHERE target_id=%s",
                (b["bundle_id"],),
            ).fetchone()[0]
            == 0
        )


def test_apply_failure_rolls_back_verdict(review, pair, db):
    b = bundle(review, pair)
    # Force the actual owning writer to fail after intake starts writing the row.
    db.execute(
        "CREATE FUNCTION review.test_fail() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'synthetic failure'; END $$"
    )
    db.execute(
        "CREATE TRIGGER test_fail BEFORE INSERT ON review.decision FOR EACH ROW EXECUTE FUNCTION review.test_fail()"
    )
    report = intake(review, b)
    assert report["rejected"] == 1
    assert db.execute("SELECT count(*) FROM review.verdict").fetchone()[0] == 0
    assert db.execute("SELECT count(*) FROM review.decision").fetchone()[0] == 0


def test_case_confirmation_publishes_gold_and_never_enters_dev(review, db):
    api, user = review
    c = case_payload()
    c.update(
        pool="golden_core",
        frozen_version="test-1",
        human_confirmed=True,
        confirmed_by=user,
        confirmed_at="2026-11-17T12:00:00Z",
    )
    iid = api.create_item("label.case", {"kind": "cases", "data": c})
    b = api.bundle([iid], assignee=user, mode="blind", pool="golden_core")
    assert intake(review, b, label="confirmed")["accepted"] == 1
    verdict = str(
        db.execute("SELECT id FROM review.verdict WHERE item_id=%s", (iid,)).fetchone()[
            0
        ]
    )
    assert api.register_case(c, verdict_id=verdict) == c["case_id"]
    assert db.execute("SELECT count(*) FROM eval.case_pool").fetchone()[0] == 1
    db.execute("SET LOCAL ROLE rail_prompt_builder")
    assert db.execute("SELECT * FROM eval.dev_cases").fetchall() == []


def test_conflict_requires_explicit_owner_adjudication(review, pair, db):
    api, _user = review
    b = bundle(review, pair)
    intake(review, b)
    other = str(
        db.execute(
            "INSERT INTO app.user_account(display_name,platform_role) VALUES ('Synthetic second','reviewer') RETURNING id"
        ).fetchone()[0]
    )
    b2 = api.bundle([b["items"][0]["item_id"]], assignee=other, mode="blind")
    api.as_actor(other).import_return(returned(b2, label="yes"))
    verdict = str(
        db.execute(
            "SELECT id FROM review.verdict WHERE reviewer_user_id=%s", (other,)
        ).fetchone()[0]
    )
    with pytest.raises(psycopg.Error, match="adjudication"), db.transaction():
        api.as_actor(other).apply(b["items"][0]["item_id"], verdict)
    # Owner reviews the same exact payload, then explicitly adjudicates its verdict.
    own = api.bundle([b["items"][0]["item_id"]], assignee=api.actor_id, mode="blind")
    assert api.import_return(returned(own, label="yes"))["conflicting"] == 1
    verdict = str(
        db.execute(
            "SELECT id FROM review.verdict WHERE reviewer_user_id=%s", (api.actor_id,)
        ).fetchone()[0]
    )
    api.apply(b["items"][0]["item_id"], verdict, adjudicated=True)
    assert (
        db.execute(
            "SELECT status FROM fact.link_status_at(clock_timestamp()) WHERE assertion_id=%s",
            (pair["subject"],),
        ).fetchone()[0]
        == "human_accepted"
    )


def prelabel(db, iid, family="independent", evaluated="evaluated"):
    payload_hash = db.execute(
        "SELECT payload_sha256 FROM review.item WHERE id=%s", (iid,)
    ).fetchone()[0]
    p = {
        "item_id": iid,
        "input_sha256": payload_hash,
        "proposer_version": "label.synthetic@1",
        "model_family": family,
        "prompt_sha256": "a" * 64,
        "proposed_labels": [{"field": "label", "label": "yes"}],
        "abstained": False,
        "complex": False,
        "reason": None,
        "created_at": "2026-11-17T10:00:00Z",
    }
    proposer = db.execute(
        "INSERT INTO review.proposer_version(proposer_key,version,method,code_ref,model_profile,prompt_sha256) VALUES ('label.synthetic',1,'llm','synthetic',%s,%s) RETURNING id",
        (family, "a" * 64),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO review.proposal(item_id,proposer_version_id,label,features,output_valid,input_sha256) VALUES (%s,%s,'yes',%s,true,%s)",
        (iid, proposer, Jsonb({"prelabel": p}), payload_hash),
    )
    return p


def test_assisted_family_fence_and_blind_bundle_omits_proposal(review, pair, db):
    api, user = review
    iid = api.create_item(
        "match.contract_implements_project",
        pair["payload"],
        subject_record_id=pair["subject"],
        subject_refs={"evaluated_model_family": "same-family"},
    )
    prelabel(db, iid, family="same-family")
    with pytest.raises(psycopg.Error, match="independent"), db.transaction():
        api.bundle([iid], assignee=user, mode="assisted")
    blind = api.bundle([iid], assignee=user, mode="blind")
    assert "prelabel" not in blind["items"][0]
    assert "same-family" not in json.dumps(blind)


def test_assisted_intake_reports_required_audit_sample(review, pair, db):
    api, user = review
    iid = api.create_item(
        "match.contract_implements_project",
        pair["payload"],
        subject_record_id=pair["subject"],
        subject_refs={"evaluated_model_family": "evaluated"},
    )
    prelabel(db, iid)
    b = api.bundle([iid], assignee=user, mode="assisted")
    report = intake(review, b, label="yes")
    assert report["audit_required_item_ids"] == [iid]
    assert report["accepted"] == 1


def test_deferred_kind_cannot_silently_claim_an_applied_effect(review, pair):
    api, _ = review
    with pytest.raises((ValueError, psycopg.Error), match="deferred"):
        api.create_item("news.relevance", pair["payload"])


def test_promoted_case_is_removed_from_prompt_view(review, db):
    api, user = review
    c = case_payload()
    api.register_case(c)
    c.update(
        case_version=2,
        pool="golden_core",
        frozen_version="test-2",
        human_confirmed=True,
        confirmed_by=user,
        confirmed_at="2026-11-17T12:00:00Z",
    )
    iid = api.create_item("label.case", {"kind": "cases", "data": c})
    b = api.bundle([iid], assignee=user, mode="blind", pool="golden_core")
    intake(review, b, label="confirmed")
    verdict = str(
        db.execute("SELECT id FROM review.verdict WHERE item_id=%s", (iid,)).fetchone()[
            0
        ]
    )
    api.register_case(c, verdict_id=verdict)
    db.execute("SET LOCAL ROLE rail_prompt_builder")
    assert (
        db.execute(
            "SELECT * FROM eval.dev_cases WHERE case_id=%s", (c["case_id"],)
        ).fetchall()
        == []
    )


def test_same_return_conflicting_rows_never_apply_first_wins(review, pair, db):
    api, user = review
    b = bundle(review, pair)
    r = returned(b)
    other = copy.deepcopy(r["sessions"][0]["labels"][0])
    other["label"] = "yes"
    r["sessions"][0]["labels"].append(other)
    report = api.as_actor(user).import_return(r)
    assert report["accepted"] == 0 and report["conflicting"] == 2
    assert db.execute("SELECT count(*) FROM review.decision").fetchone()[0] == 0


def test_pool_and_item_kind_cannot_be_spoofed(review, pair):
    api, _ = review
    with pytest.raises((ValueError, psycopg.Error), match="payload kind"):
        api.create_item("parse.page_gold", pair["payload"])


def test_frozen_case_rejects_later_disputed_confirmation(review, db):
    api, user = review
    c = case_payload()
    c.update(
        pool="golden_core",
        frozen_version="test-1",
        human_confirmed=True,
        confirmed_by=user,
        confirmed_at="2026-11-17T12:00:00Z",
    )
    iid = api.create_item("label.case", {"kind": "cases", "data": c})
    b = api.bundle([iid], assignee=user, mode="blind", pool="golden_core")
    intake(review, b, label="confirmed")
    verdict = str(
        db.execute("SELECT id FROM review.verdict WHERE item_id=%s", (iid,)).fetchone()[
            0
        ]
    )
    other = str(
        db.execute(
            "INSERT INTO app.user_account(display_name,platform_role) VALUES ('Synthetic disputed','reviewer') RETURNING id"
        ).fetchone()[0]
    )
    b2 = api.bundle([iid], assignee=other, mode="blind", pool="golden_core")
    assert (
        api.as_actor(other).import_return(returned(b2, label="unsure"))["conflicting"]
        == 1
    )
    with pytest.raises((ValueError, psycopg.Error), match="conflict|current"):
        api.register_case(c, verdict_id=verdict)


def test_payload_hash_is_portable_for_page_geometry(db):
    from railway_engine.review import digest

    value = {
        "bbox_norm": [0.0000001, 0.0, 1.0, 0.75],
        "unicode": "árvíz",
        "nested": {"negative_zero": -0.0},
    }
    assert db.execute("SELECT review.digest(%s)", (Jsonb(value),)).fetchone()[
        0
    ] == digest(value)


def test_saved_result_keeps_pins_and_reports_later_reversal(review, pair, db):
    api, user = review
    b = bundle(review, pair)
    intake(review, b, label="yes")
    decision = db.execute("SELECT id FROM review.decision").fetchone()[0]
    conversation = db.execute(
        "INSERT INTO conv.conversation(workspace_id,created_by,title) VALUES (%s,%s,'Synthetic snapshot') RETURNING id",
        (api.workspace_id, user),
    ).fetchone()[0]
    rid = db.execute(
        """INSERT INTO serve.derived_result(workspace_id,conversation_id,handle,kind,normalised_args,source_asof,source_time_basis,system_asof,engine,engine_version,status,output,row_count,input_manifest_digest,output_digest)
    VALUES (%s,%s,%s,'record_detail','{}',clock_timestamp(),'captured',clock_timestamp(),'postgres','synthetic','success','{"amount":"100.01"}',1,%s,%s) RETURNING id""",
        (api.workspace_id, conversation, "h_" + uuid4().hex, "a" * 64, "b" * 64),
    ).fetchone()[0]
    db.execute(
        "INSERT INTO serve.result_input(workspace_id,result_id,output_row_key,output_column,input_record_id,role,decision_id) VALUES (%s,%s,'row','value',%s,'link',%s)",
        (api.workspace_id, rid, pair["subject"], decision),
    )
    assert api.reversed_links(str(rid)) == []
    intake(review, b, label="no", revision=2)
    flags = api.reversed_links(str(rid))
    assert len(flags) == 1 and flags[0]["pinned_decision_id"] == str(decision)
    assert flags[0]["status"] == "rejected"
    assert api.reversed_links(str(uuid4())) == []
    assert (
        db.execute(
            "SELECT decision_id FROM serve.result_input WHERE result_id=%s", (rid,)
        ).fetchone()[0]
        == decision
    )
    assert db.execute(
        "SELECT output FROM serve.derived_result WHERE id=%s", (rid,)
    ).fetchone()[0] == {"amount": "100.01"}
    foreign = str(
        db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0]
    )
    from railway_engine.review import Review

    assert (
        Review(db, actor_id=user, workspace_id=foreign).reversed_links(str(rid)) == []
    )


@pytest.mark.parametrize(
    "session,kind,label,schema",
    [
        ("answers", "judge.claim_support", "supports", "answer"),
        ("pages", "parse.page_gold", "confirmed", "page-gold"),
    ],
)
def test_answer_and_page_labels_remain_bound_to_issued_payload(
    review, db, session, kind, label, schema
):
    from pathlib import Path

    api, user = review
    examples = json.loads(
        (
            Path(__file__).resolve().parents[3] / "contracts/examples/manifest.json"
        ).read_text()
    )["examples"]
    payload = copy.deepcopy(
        next(
            x["instance"]
            for x in examples
            if x["schema"] == f"schema/{schema}.schema.json" and x["valid"]
        )
    )
    iid = api.create_item(kind, {"kind": session, "data": payload})
    b = api.bundle([iid], assignee=user, mode="blind", pool=payload.get("pool", "dev"))
    result = intake(review, b, label=label)
    assert result["counts_by_kind"] == {kind: 1}
    row = db.execute(
        "SELECT i.payload,v.sub_labels->>'payload_sha256' FROM review.item i JOIN review.verdict v ON v.item_id=i.id WHERE i.id=%s",
        (iid,),
    ).fetchone()
    assert row[0]["data"] == payload and row[1] == b["items"][0]["payload_sha256"]


def test_gold_confirmation_time_comes_from_persisted_human_verdict(review, db):
    api, user = review
    c = case_payload()
    c.update(
        pool="golden_core",
        frozen_version="test-1",
        human_confirmed=True,
        confirmed_by=user,
        confirmed_at="2099-01-01T00:00:00Z",
    )
    iid = api.create_item("label.case", {"kind": "cases", "data": c})
    b = api.bundle([iid], assignee=user, mode="blind", pool="golden_core")
    intake(review, b, label="confirmed")
    verdict, at = db.execute(
        "SELECT id,created_at FROM review.verdict WHERE item_id=%s", (iid,)
    ).fetchone()
    api.register_case(c, verdict_id=str(verdict))
    assert (
        db.execute(
            "SELECT (payload->>'confirmed_at')::timestamptz FROM eval.case_pool WHERE case_id=%s",
            (c["case_id"],),
        ).fetchone()[0]
        == at
    )
