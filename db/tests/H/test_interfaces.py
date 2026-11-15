"""Exercise the installed component CLI and real J publication transaction."""

import io
import json
import os
import subprocess
import sys
from uuid import UUID, uuid4

import psycopg
import pytest
from .test_review import case_payload, returned

from infra.containers.test_support import migrated_test_database


@pytest.fixture
def isolated():
    with migrated_test_database(
        {"DA", "DB", "DC", "T", "S", "G", "R", "J", "H"},
        "postgresql://postgres@127.0.0.1:55440/postgres",
    ) as url:
        yield url


@pytest.fixture
def storage(isolated, tmp_path):
    from railway_engine.storage import Storage
    marker = tmp_path / 'README.md'
    marker.write_text('Synthetic H drive')
    root = tmp_path / 'raw'
    root.mkdir()
    with psycopg.connect(isolated, autocommit=True) as db:
        yield Storage(root, db, mount_marker=marker)


def seed(url):
    from railway_engine.review import Review

    with psycopg.connect(url) as db:
        owner, ws = db.execute(
            "SELECT u.id,w.id FROM app.user_account u CROSS JOIN app.workspace w WHERE u.platform_role='admin' AND w.slug='team'"
        ).fetchone()
        api = Review(db, actor_id=owner, workspace_id=ws)
        iid = api.create_item("label.case", {"kind": "cases", "data": case_payload()})
    return str(owner), str(ws), iid


def test_cli_bundle_and_import_round_trip(isolated, tmp_path):
    owner, ws, iid = seed(isolated)
    env = dict(
        os.environ, RAIL_DATABASE_URL=isolated, RAIL_USER_ID=owner, RAIL_WORKSPACE_ID=ws
    )
    request = tmp_path / "reviewed-list.json"
    out = tmp_path / "bundle.json"
    ret = tmp_path / "return.json"
    request.write_text(
        json.dumps(
            {"item_ids": [iid], "assignee": owner, "mode": "blind", "pool": "dev"}
        )
    )
    command = [sys.executable, "-m", "railway_engine", "component", "review"]
    proc = subprocess.run(
        command + ["bundle", "--list", str(request), "--output", str(out)],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    b = json.loads(out.read_text())
    ret.write_text(json.dumps(returned(b, label="confirmed")))
    proc = subprocess.run(
        command + ["import", "--return", str(ret)],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert json.loads(proc.stdout)["accepted"] == 1
    proc = subprocess.run(
        command + ["import", "--return", str(ret)],
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0 and json.loads(proc.stdout)["duplicate"] is True


def context(url, key, payload, owner, ws):
    from railway_engine.jobs.runner import JobContext, Jobs
    from railway_engine.jobs.worker import HandlerContext
    from railway_engine.review.handlers import processor_manifests

    jobs = Jobs(url)
    for manifest in processor_manifests():
        jobs.register(manifest)
    request = JobContext(UUID(ws), uuid4(), UUID(owner))
    jobs.submit(key, payload, context=request, priority_class="admin")
    claim = jobs.claim("h-test", lanes=["cpu"], queue_keys=["review.admin"])
    assert claim is not None
    return jobs, HandlerContext(jobs, claim), request


def job_fixture(url, job, storage):
    import hashlib

    from .conftest import publish_pair

    from railway_engine.review import Review
    from railway_engine.review.handlers import (
        apply_job,
        bundle_job,
        identifier_job,
        intake_job,
    )

    owner, ws, iid = seed(url)
    data = None
    with psycopg.connect(url) as db:
        api = Review(db, actor_id=owner, workspace_id=ws)
        if job == "bundle":
            key = "review.bundle@1"
            payload = {"item_ids": [iid], "assignee": owner, "mode": "blind"}
            handler = bundle_job
        elif job == "identifier":
            pair = publish_pair(db)
            iid = api.create_item(
                "match.contract_implements_project",
                pair["payload"],
                subject_record_id=pair["subject"],
            )
            sha = api._one("SELECT review.get_item(%s)", (iid,))["payload_sha256"]
            key = "match.identifier@1"
            payload = {
                "subject_id": pair["payload"]["data"]["subject_id"],
                "object_id": pair["payload"]["data"]["object_id"],
                "scheme": "action",
                "namespace": "EU",
                "value": "SYNTHETIC-1",
                "payload_sha256": sha,
            }
            handler = identifier_job
        else:
            b = api.bundle([iid], assignee=owner, mode="blind")
            if job == "intake":
                data = json.dumps(returned(b, label="confirmed")).encode()
                sha = hashlib.sha256(data).hexdigest()
                key = "review.intake@1"
                payload = {
                    "bundle_sha256": b["bundle_sha256"],
                    "return_artifact_sha": sha,
                }
                handler = intake_job
            else:
                api.import_return(returned(b, label="confirmed"))
                vid, sha = db.execute(
                    "SELECT v.id,i.payload_sha256 FROM review.verdict v JOIN review.item i ON i.id=v.item_id"
                ).fetchone()
                key = "review.apply@1"
                payload = {
                    "item_id": iid,
                    "verdict_id": str(vid),
                    "payload_sha256": sha,
                    "revision": 1,
                }
                handler = apply_job
    jobs, ctx, request = context(url, key, payload, owner, ws)
    if job == "intake":
        source = storage.scalar("SELECT id FROM raw.source WHERE source_key='system-storage'")
        registered = storage.put(io.BytesIO(data), {
            'source_id':str(source), 'artifact_class':'upload',
            'durability':'unique_derived', 'retention_class':'unique_derived',
            'run_id':str(ctx.claim.run['id']), 'media_type':'application/json'})
        assert registered['sha256'] == payload['return_artifact_sha']
        ctx.storage = storage
    return jobs, ctx, request, handler, payload


@pytest.mark.parametrize("job", ["bundle", "intake", "apply", "identifier"])
def test_job_duplicate_effect(isolated, job, storage):
    _jobs, ctx, _request, handler, payload = job_fixture(isolated, job, storage)
    first = handler(ctx, payload)
    with psycopg.connect(isolated) as db:
        before = [
            db.execute(f"SELECT count(*) FROM review.{table}").fetchone()[0]
            for table in ("bundle", "verdict", "decision", "proposal")
        ]
    assert handler(ctx, payload) == first
    with psycopg.connect(isolated) as db:
        after = [
            db.execute(f"SELECT count(*) FROM review.{table}").fetchone()[0]
            for table in ("bundle", "verdict", "decision", "proposal")
        ]
        assert before == after
        assert (
            db.execute(
                "SELECT status FROM ops.run WHERE id=%s", (ctx.claim.run["id"],)
            ).fetchone()[0]
            == "succeeded"
        )
        assert db.execute("SELECT count(*) FROM review.decision").fetchone()[0] == (
            0 if job in ("bundle", "identifier") else 1
        )
        if job == "identifier":
            assert db.execute(
                "SELECT label,probability FROM review.proposal"
            ).fetchone() == ("yes", None)


@pytest.mark.parametrize("job", ["bundle", "intake", "apply", "identifier"])
def test_job_killed_at_publication(isolated, job, storage):
    from railway_engine.jobs.runner import LeaseLost

    jobs, ctx, request, handler, payload = job_fixture(isolated, job, storage)
    with psycopg.connect(isolated) as db:
        before = [
            db.execute(f"SELECT count(*) FROM review.{table}").fetchone()[0]
            for table in ("bundle", "verdict", "decision", "proposal")
        ]
    jobs.cancel(ctx.claim.run["id"], context=request)
    with pytest.raises(LeaseLost):
        handler(ctx, payload)
    with psycopg.connect(isolated) as db:
        after = [
            db.execute(f"SELECT count(*) FROM review.{table}").fetchone()[0]
            for table in ("bundle", "verdict", "decision", "proposal")
        ]
        assert before == after


def test_concurrent_return_import_is_once(isolated):
    from concurrent.futures import ThreadPoolExecutor

    from railway_engine.review import Review

    owner, ws, iid = seed(isolated)
    with psycopg.connect(isolated) as db:
        b = Review(db, actor_id=owner, workspace_id=ws).bundle(
            [iid], assignee=owner, mode="blind"
        )
    r = returned(b, label="confirmed")

    def submit():
        with psycopg.connect(isolated) as db:
            db.execute("SET LOCAL ROLE review_writer")
            return Review(db, actor_id=owner, workspace_id=ws).import_return(r)

    with ThreadPoolExecutor(max_workers=2) as workers:
        futures = [workers.submit(submit) for _ in range(2)]
        reports = [future.result(timeout=10) for future in futures]
    assert sorted(r["duplicate"] for r in reports) == [False, True]
    with psycopg.connect(isolated) as db:
        assert db.execute("SELECT count(*) FROM review.verdict").fetchone()[0] == 1
        assert db.execute("SELECT count(*) FROM review.decision").fetchone()[0] == 1
