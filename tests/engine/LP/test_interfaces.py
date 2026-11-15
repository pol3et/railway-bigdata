"""Real CLI exports and imported audits; no manual claims about human gold."""

import copy
import json
import os
import subprocess
import sys

import pytest
from .conftest import returned
from .test_prelabel import run, service

from railway_engine.review import digest


@pytest.mark.parametrize("mode", ["assisted", "blind"])
def test_cli_prepares_issued_bundle(lp, env, mode):
    item = env.item()
    if mode == "assisted":
        run(lp, env, item)
    assignment = env.tmp / "checkpoint.json"
    assignment.write_text(
        json.dumps({"item_ids": [item["id"]], "assignee": env.reviewer})
    )
    out = env.tmp / "export"
    command = [
        sys.executable,
        "-m",
        "railway_engine",
        "component",
        "labelling",
        "prepare",
        "--assignment",
        str(assignment),
        "--mode",
        mode,
        "--out",
        str(out),
    ]
    process = subprocess.run(
        command,
        capture_output=True,
        text=True,
        check=False,
        env=dict(
            os.environ,
            RAIL_DATABASE_URL=env.url,
            RAIL_USER_ID=env.owner,
            RAIL_WORKSPACE_ID=env.ws,
        ),
    )
    assert process.returncode == 0, process.stderr
    bundle = json.loads((out / "bundle.json").read_text())
    assert bundle["mode"] == mode
    assert ("prelabel" in bundle["items"][0]) is (mode == "assisted")
    assert (
        env.api.as_actor(env.reviewer).import_return(returned(bundle))["accepted"] == 1
    )


def test_assisted_requires_real_proposal_and_exports_no_fake_fallback(lp, env):
    item = env.item()
    with pytest.raises(ValueError, match="unavailable"):
        lp.prepare(env.api, [item["id"]], assignee=env.reviewer, mode="assisted")
    assert env.db.execute("SELECT count(*) FROM review.bundle").fetchone()[0] == 0


def test_accepted_sample_is_issued_to_different_reviewer_blind(lp, env):
    item = env.item()
    run(lp, env, item)
    assisted = lp.prepare(
        env.api, [item["id"]], assignee=env.reviewer, mode="assisted"
    )["bundle"]
    labels = returned(assisted)
    env.api.as_actor(env.reviewer).import_return(labels)
    with pytest.raises(ValueError, match="independent person"):
        lp.prepare_audit(env.api, digest(labels), assignee=env.reviewer)
    audited = lp.prepare_audit(env.api, digest(labels), assignee=env.owner)
    assert audited["bundle"]["mode"] == "blind"
    assert "prelabel" not in json.dumps(audited["bundle"])
    assert env.api.import_return(returned(audited["bundle"]))["accepted"] == 1
    blind = env.db.execute(
        "SELECT blind FROM review.verdict ORDER BY created_at"
    ).fetchall()
    assert blind == [(False,), (True,)]


@pytest.mark.parametrize(
    "field,value",
    [
        ("input_sha256", "0" * 64),
        ("prompt_sha256", "0" * 64),
        ("model_family", "other"),
    ],
)
def test_stale_job_cannot_call_gateway(lp, env, field, value):
    item = env.item()
    proposer = service(lp, env)
    payload = proposer.job_payload(item["id"])
    payload[field] = value
    with pytest.raises(ValueError, match="stale"):
        proposer.propose(payload, {"kind": "job", "run_id": "unused", "step": "test"})
    assert env.calls == []


def test_unknown_evaluated_identity_refused(lp, env):
    item = env.item(evaluated_model_family=None)
    with pytest.raises(ValueError, match="independent"):
        service(lp, env).job_payload(item["id"])


def test_prelabel_cannot_confirm_own_return(lp, env):
    item = env.item()
    run(lp, env, item)
    b = lp.prepare(env.api, [item["id"]], assignee=env.reviewer, mode="assisted")[
        "bundle"
    ]
    receipt = env.api.as_actor(env.reviewer).import_return(returned(b, human=False))
    assert receipt["rejected"] == 1 and receipt["accepted"] == 0
    assert env.db.execute("SELECT count(*) FROM review.verdict").fetchone()[0] == 0


def test_prompt_tuning_rejects_unconfirmed_and_noncorrection(lp, env):
    item = env.item()
    b = env.api.bundle([item["id"]], assignee=env.reviewer, mode="blind")
    env.api.as_actor(env.reviewer).import_return(returned(b))
    vid = str(env.db.execute("SELECT id FROM review.verdict").fetchone()[0])
    with pytest.raises(ValueError, match="correction"):
        lp.learn(env.api, lp.Prompt.load(), [vid])


def test_blind_audit_never_becomes_development_training(lp, env):
    item = env.item()
    b = lp.prepare(env.api, [item["id"]], assignee=env.reviewer, mode="blind")["bundle"]
    env.api.as_actor(env.reviewer).import_return(
        returned(b, confirmation="needs_change")
    )
    vid = str(env.db.execute("SELECT id FROM review.verdict").fetchone()[0])
    with pytest.raises(ValueError, match="development"):
        lp.learn(env.api, lp.Prompt.load(), [vid])


def test_page_without_image_never_calls_model(lp, env):
    item = env.item(kind="pages")
    proposer = service(lp, env)
    with pytest.raises(ValueError, match="image evidence"):
        proposer.propose(
            proposer.job_payload(item["id"]),
            {"kind": "job", "run_id": "unused", "step": "test"},
        )
    assert env.calls == []


def test_model_cannot_propose_confirmation_identity(lp, env):
    item = env.item()
    env.answer["proposed_labels"].append({"field": "confirmed_by", "label": env.owner})
    run(lp, env, item)
    assert len(env.calls) == 2  # One bounded retry, then a durable invalid abstention.
    assert env.db.execute(
        "SELECT label,output_valid FROM review.proposal"
    ).fetchone() == ("abstain", False)
    assert env.db.execute("SELECT count(*) FROM review.verdict").fetchone()[0] == 0
    with pytest.raises(ValueError, match="unavailable"):
        lp.prepare(env.api, [item["id"]], assignee=env.reviewer, mode="assisted")


@pytest.mark.parametrize(
    "labels",
    [
        [{"field": "label", "label": "invented"}],
        [{"field": "label", "label": "confirmed"}] * 2,
        [],
    ],
)
def test_invalid_label_never_becomes_accepted_proposal(lp, env, labels):
    item = env.item()
    env.answer["proposed_labels"] = labels
    run(lp, env, item)
    assert env.db.execute(
        "SELECT label,output_valid FROM review.proposal"
    ).fetchone() == ("abstain", False)
    assert len(env.calls) == 2


def test_changed_prompt_example_cannot_bypass_provenance(lp, env):
    item = env.item()
    b = env.api.bundle([item["id"]], assignee=env.reviewer, mode="blind")
    env.api.as_actor(env.reviewer).import_return(
        returned(b, confirmation="needs_change")
    )
    vid = str(env.db.execute("SELECT id FROM review.verdict").fetchone()[0])
    prompt = lp.learn(env.api, lp.Prompt.load(), [vid])
    changed = prompt.document
    changed["examples"][0]["label"] = "injected"
    proposer = lp.Prelabeller(env.api, env.gateway, lp.Prompt.from_document(changed))
    with pytest.raises(ValueError, match="provenance"):
        proposer.propose(
            proposer.job_payload(item["id"]),
            {"kind": "job", "run_id": "unused", "step": "test"},
        )
    assert env.calls == []


def test_cancelled_job_does_not_start_model_call(lp, env):
    from uuid import UUID, uuid4

    from railway_engine.jobs.runner import JobContext, Jobs, LeaseLost
    from railway_engine.jobs.worker import HandlerContext
    from railway_engine.labelling.handlers import (
        prelabel_job,
        processor_manifests,
        submit,
    )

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
    jobs.cancel(claim.run["id"], context=request)
    with pytest.raises(LeaseLost):
        prelabel_job(ctx, claim.run["payload"])
    assert env.calls == []


def test_heldout_page_alias_cannot_tune(lp, env):
    item = env.item(kind="pages")
    b = env.api.bundle([item["id"]], assignee=env.reviewer, mode="blind")
    env.api.as_actor(env.reviewer).import_return(
        returned(b, confirmation="needs_change")
    )
    vid = str(env.db.execute("SELECT id FROM review.verdict").fetchone()[0])
    page = copy.deepcopy(item["payload"])
    page["data"].update(
        pool="golden_core",
        human_confirmed=True,
        confirmed_by=env.reviewer,
        confirmed_at="2026-11-17T12:00:00Z",
    )
    env.api.create_item("parse.page_gold", page, subject_refs={"pool": "golden_core"})
    with pytest.raises(ValueError, match="development"):
        lp.learn(env.api, lp.Prompt.load(), [vid])


def test_golden_answer_counts_only_after_persisted_human_revision(lp, env):
    item = env.item()
    case = copy.deepcopy(item["payload"]["data"])
    case.update(
        case_version=2,
        pool="golden_core",
        frozen_version="synthetic-checkpoint",
        human_confirmed=True,
        confirmed_by=env.owner,
        confirmed_at="2026-11-17T12:00:00Z",
    )
    case["payload_sha256"] = digest(
        {k: v for k, v in case.items() if k != "payload_sha256"}
    )
    iid = env.api.create_item(
        "label.case", {"kind": "cases", "data": case}, subject_refs=item["subject_refs"]
    )
    golden_item = env.api._one("SELECT review.get_item(%s)", (iid,))
    run(lp, env, golden_item)
    with pytest.raises(Exception, match="persisted human verdict"):
        env.api.register_case(case)
    b = lp.prepare(env.api, [iid], assignee=env.reviewer, mode="assisted")["bundle"]
    env.api.as_actor(env.reviewer).import_return(returned(b))
    vid = str(
        env.db.execute(
            "SELECT id FROM review.verdict WHERE item_id=%s", (iid,)
        ).fetchone()[0]
    )
    env.api.register_case(case, verdict_id=vid)
    saved = env.db.execute(
        "SELECT payload FROM eval.case_pool WHERE pool='golden_core'"
    ).fetchone()[0]
    assert saved["confirmed_by"] == env.reviewer and saved["human_confirmed"] is True
    with pytest.raises(ValueError, match="development"):
        lp.learn(env.api, lp.Prompt.load(), [vid])


def test_scope_mismatch_rejected_before_gateway(lp, env):
    item = env.item()
    proposer = service(lp, env)
    proposer.gateway.workspace_id = "00000000-0000-4000-8000-000000000000"
    with pytest.raises(ValueError, match="workspace"):
        proposer.job_payload(item["id"])
    assert env.calls == []


def test_audit_status_reports_pending_then_disagreement(lp, env):
    item = env.item()
    run(lp, env, item)
    b = lp.prepare(env.api, [item["id"]], assignee=env.reviewer, mode="assisted")[
        "bundle"
    ]
    labels = returned(b)
    env.api.as_actor(env.reviewer).import_return(labels)
    assert lp.audit_status(env.api, digest(labels))["pending"] == [item["id"]]
    audit = lp.prepare_audit(env.api, digest(labels), assignee=env.owner)["bundle"]
    correction = returned(audit, label="unsure", confirmation="unsure")
    env.api.import_return(correction)
    status = lp.audit_status(env.api, digest(labels))
    assert status["conflicts"] == [item["id"]] and status["agreed"] == []
    assert status["completed"] is True and status["requires_adjudication"] is True


def test_page_image_must_match_registered_input_hash(lp, env):
    item = env.item(kind="pages")
    proposer = service(lp, env)
    with pytest.raises(ValueError, match="image hash"):
        proposer.propose(
            proposer.job_payload(item["id"]),
            {"kind": "job", "run_id": "unused", "step": "test"},
            images=["data:image/png;base64,QUJD"],
        )
    assert env.calls == []


def test_correction_examples_keep_needs_change_provenance(lp, env):
    item = env.item()
    b = env.api.bundle([item["id"]], assignee=env.reviewer, mode="blind")
    labels = returned(b, confirmation="needs_change")
    labels["sessions"][0]["labels"][0]["note"] = (
        "The source does not support the draft number."
    )
    env.api.as_actor(env.reviewer).import_return(labels)
    vid = str(env.db.execute("SELECT id FROM review.verdict").fetchone()[0])
    new = lp.learn(env.api, lp.Prompt.load(), [vid])
    assert new.document["examples"][0]["confirmation"] == "needs_change"
    assert (
        new.document["examples"][0]["note"]
        == "The source does not support the draft number."
    )


def test_processor_manifest_uses_frozen_contract_and_runtime_adapter(lp):
    from pathlib import Path

    from jsonschema import Draft202012Validator, FormatChecker

    from railway_engine.jobs.registry import validate_manifest
    from railway_engine.labelling.handlers import processor_manifests
    from railway_engine.review import ROOT

    schema = json.loads((ROOT / "contracts/jobs/processor.schema.json").read_text())
    path = Path(lp.__file__).with_name("processors.json")
    frozen = json.loads(path.read_text())[0]
    Draft202012Validator(schema, format_checker=FormatChecker()).validate(frozen)
    validate_manifest(processor_manifests()[0])
