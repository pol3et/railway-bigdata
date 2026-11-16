"""Mutations caught: family bypass, automatic gold, exposed blind predictions, and tuning leakage."""

import json
from uuid import UUID, uuid4

import pytest
from .conftest import returned

from railway_engine.review import digest


def service(lp, env):
    return lp.Prelabeller(env.api, env.gateway, lp.Prompt.load())


def test_budget_adapter_preserves_course_uncapped_money(lp, env):
    actual = service(lp, env).room_left('label.prelabel')
    assert actual == env.gateway.room_left('label.prelabel')
    assert actual['money_left'] is None


def run(lp, env, item):
    from railway_engine.jobs.runner import JobContext, Jobs
    from railway_engine.jobs.worker import HandlerContext
    from railway_engine.labelling.handlers import (
        prelabel_job,
        processor_manifests,
        submit,
    )

    proposer = service(lp, env)
    jobs = Jobs(env.url, budget=proposer.room_left)
    for manifest in processor_manifests():
        jobs.register(manifest)
    request = JobContext(UUID(env.ws), uuid4(), UUID(env.owner))
    queued = submit(jobs, proposer, item["id"], context=request)
    claim = jobs.claim(
        "synthetic-lp", lanes=["model"], queue_keys=["batch.label.prelabel"]
    )
    assert claim is not None
    ctx = HandlerContext(jobs, claim)
    ctx.prelabeller = proposer
    result = prelabel_job(ctx, claim.run["payload"])
    return proposer, jobs, ctx, request, result, queued


@pytest.mark.parametrize("family", ["evaluated-family", " EVALUATED-FAMILY ", ""])
def test_same_family_prelabel_refused(lp, env, family):
    item = env.item()
    env.gateway.profile.family = family
    with pytest.raises(ValueError, match="independent"):
        service(lp, env).job_payload(item["id"])
    assert env.calls == []


@pytest.mark.parametrize(
    "field,value", [("model_id", "system-model"), ("system_id", "evaluated-system")]
)
def test_same_system_or_model_refused(lp, env, field, value):
    item = env.item()
    proposer = service(lp, env)
    if field == "model_id":
        env.gateway.profile.model_id = value
    else:
        proposer.system_id = value
    with pytest.raises(ValueError, match="independent"):
        proposer.job_payload(item["id"])


def test_prelabel_is_not_human_gold(lp, env):
    item = env.item()
    run(lp, env, item)
    assert env.db.execute("SELECT count(*) FROM review.verdict").fetchone()[0] == 0
    assert env.db.execute("SELECT count(*) FROM review.decision").fetchone()[0] == 0
    assert (
        env.db.execute(
            "SELECT payload->>'human_confirmed' FROM eval.case_pool"
        ).fetchone()[0]
        == "false"
    )
    proposal, call_role, queue = env.db.execute(
        "SELECT p.features->'prelabel',c.role_label,r.queue_key FROM review.proposal p JOIN ops.model_call c ON c.id=p.model_call_id JOIN ops.run r ON r.id=p.run_id"
    ).fetchone()
    assert proposal["input_sha256"] == item["payload_sha256"]
    assert proposal["proposed_labels"] == [{"field": "label", "label": "confirmed"}]
    assert call_role == "label.prelabel" and queue == "batch.label.prelabel"
    assert env.calls[0].get("tools") is None


def test_correct_click_preserves_human_confirmation(lp, env):
    item = env.item()
    run(lp, env, item)
    prepared = lp.prepare(env.api, [item["id"]], assignee=env.reviewer, mode="assisted")
    receipt = env.api.as_actor(env.reviewer).import_return(returned(prepared["bundle"]))
    assert receipt["accepted"] == 1 and receipt["audit_required_item_ids"] == [
        item["id"]
    ]
    row = env.db.execute(
        "SELECT reviewer_user_id,sub_labels,revision FROM review.verdict"
    ).fetchone()
    assert (
        str(row[0]) == env.reviewer
        and row[1]["human_confirmed"] is True
        and row[2] == 1
    )


@pytest.mark.parametrize("kind", ["cases", "pages"])
def test_blind_export_contains_no_prediction(lp, env, kind):
    item = env.item(kind=kind)
    prepared = lp.prepare(env.api, [item["id"]], assignee=env.reviewer, mode="blind")
    bundle = prepared["bundle"]
    data = bundle["items"][0]["payload"]["data"]
    assert "prelabel" not in json.dumps(bundle) and "model_family" not in json.dumps(
        bundle
    )
    assert data["human_confirmed"] is False
    if kind == "cases":
        assert (
            data["expected_answer"]["claims"] == [] and data["required_passages"] == []
        )
    else:
        assert (
            data["cells"] == []
            and data["regions"] == []
            and data["reading_order"] == []
        )
    assert (
        env.api._one("SELECT review.bundle_document(%s)", (bundle["bundle_sha256"],))
        == bundle
    )
    assert (
        env.api.as_actor(env.reviewer).import_return(returned(bundle))["accepted"] == 1
    )


def test_audit_sample_selection_is_reproducible(lp):
    ids = [str(UUID(int=i)) for i in range(1, 42)]
    expected = sorted(ids, key=digest)[
        :3
    ]  # Same independent rule as H's persisted intake receipt.
    assert (
        lp.audit_sample(ids) == expected == lp.audit_sample(list(reversed(ids)) + ids)
    )
    assert lp.audit_sample([]) == []
    assert len(lp.audit_sample(ids[:20])) == 1


@pytest.mark.parametrize("pool", ["judge_validation", "judge_calibration", "canary"])
def test_heldout_correction_not_added_to_prompt(lp, env, pool):
    item = env.item(pool=pool)
    b = env.api.bundle([item["id"]], assignee=env.reviewer, mode="blind", pool=pool)
    env.api.as_actor(env.reviewer).import_return(
        returned(b, confirmation="needs_change")
    )
    vid = str(env.db.execute("SELECT id FROM review.verdict").fetchone()[0])
    with pytest.raises(ValueError, match="development"):
        lp.learn(
            env.api, lp.Prompt.load(), [vid], rules=["Use only supported evidence."]
        )
    assert env.db.execute("SELECT count(*) FROM eval.case_exposure").fetchone()[0] == 0


def test_dev_correction_creates_new_prompt_version(lp, env):
    item = env.item()
    b = env.api.bundle([item["id"]], assignee=env.reviewer, mode="blind")
    env.api.as_actor(env.reviewer).import_return(
        returned(b, confirmation="needs_change")
    )
    vid = str(env.db.execute("SELECT id FROM review.verdict").fetchone()[0])
    old = lp.Prompt.load()
    new = lp.learn(env.api, old, [vid], rules=["Keep missing years explicit."])
    assert new.version == old.version + 1 and new.sha256 != old.sha256
    assert (
        new.document["parent_sha256"] == old.sha256 and old.document["examples"] == []
    )
    assert new.document["examples"][0]["verdict_id"] == vid
    assert "Keep missing years explicit." in new.document["rules"]
    assert (
        env.db.execute("SELECT exposed_to_kind FROM eval.case_exposure").fetchone()[0]
        == "proposer_version"
    )
    assert (
        lp.learn(env.api, old, [vid], rules=["Keep missing years explicit."]).sha256
        == new.sha256
    )


@pytest.mark.parametrize("flag", ["abstained", "complex"])
def test_abstention_escalates(lp, env, flag):
    item = env.item()
    env.answer.update({flag: True, "reason": "Insufficient source evidence"})
    if flag == "abstained":
        env.answer["proposed_labels"] = []
    run(lp, env, item)
    p = lp.prepare(env.api, [item["id"]], assignee=env.reviewer, mode="assisted")
    assert p["escalations"] == [item["id"]]
    assert p["bundle"]["items"][0]["prelabel"]["abstained"] is True
    assert env.db.execute("SELECT count(*) FROM review.decision").fetchone()[0] == 0


def test_job_duplicate_effect(lp, env):
    from railway_engine.labelling.handlers import prelabel_job, submit

    item = env.item()
    proposer, jobs, ctx, request, result, queued = run(lp, env, item)
    assert prelabel_job(ctx, ctx.claim.run["payload"]) == result
    assert (
        submit(jobs, proposer, item["id"], context=request)["run_id"]
        == queued["run_id"]
    )
    assert len(env.calls) == 1
    assert env.db.execute("SELECT count(*) FROM review.proposal").fetchone()[0] == 1


def test_job_killed_at_publication(lp, env, monkeypatch):
    from railway_engine.jobs.runner import JobContext, Jobs, LeaseLost
    from railway_engine.jobs.worker import HandlerContext
    from railway_engine.labelling.handlers import (
        prelabel_job,
        processor_manifests,
        submit,
    )

    # The first schema-valid answer fails semantic validation; repair succeeds.
    transport = env.gateway.transport

    def repair_transport(profile, request):
        response = transport(profile, request)
        if len(env.calls) == 1:
            response['output']['proposed_labels'] *= 2
        return response

    env.gateway.transport = repair_transport
    item = env.item()
    proposer = service(lp, env)
    jobs = Jobs(env.url, budget=proposer.room_left)
    jobs.register(processor_manifests()[0])
    request = JobContext(UUID(env.ws), uuid4(), UUID(env.owner))
    submit(jobs, proposer, item["id"], context=request)
    claim = jobs.claim(
        "synthetic-lp", lanes=["model"], queue_keys=["batch.label.prelabel"]
    )
    ctx = HandlerContext(jobs, claim)
    ctx.prelabeller = proposer
    complete = jobs.complete

    def killed(*args, **kwargs):
        raise LeaseLost("Synthetic loss after proposal write")

    monkeypatch.setattr(jobs, "complete", killed)
    with pytest.raises(LeaseLost):
        prelabel_job(ctx, claim.run["payload"])
    assert env.db.execute("SELECT count(*) FROM review.proposal").fetchone()[0] == 0
    assert env.db.execute("SELECT count(*) FROM ops.model_call").fetchone()[0] == 2
    monkeypatch.setattr(jobs, "complete", complete)
    prelabel_job(ctx, claim.run["payload"])
    assert len(env.calls) == 2  # Both paid attempts survive publication rollback.
    assert env.db.execute("SELECT count(*) FROM review.proposal").fetchone()[0] == 1
