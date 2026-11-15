"""Real J/R integration: duplicate submission and interrupted manifest publication."""

import importlib
import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator


def test_processor_uses_canonical_contract(api):
    root = Path(__file__).resolve().parents[3]
    manifest = json.loads(
        (root / "src/railway_engine/documents/images/processors.json").read_text()
    )
    schema = json.loads((root / "contracts/jobs/processor.schema.json").read_text())
    Draft202012Validator(schema).validate(manifest)
    assert manifest["lane"] == "doc" and manifest["network"] == "none"


def new_store(env):
    import psycopg

    from railway_engine.storage import Storage

    return Storage(
        env["store"].root,
        psycopg.connect(env["doc_dsn"], autocommit=True),
        mount_marker=env["store"].marker,
    )


def claim(env):
    return env["jobs"].claim("d-worker", lanes=["doc"], queue_keys=["documents"])


def test_page_images_duplicate_effect(env, monkeypatch):
    from railway_engine.jobs.worker import HandlerContext

    module = importlib.import_module("railway_engine.documents.images.jobs")
    monkeypatch.setattr(module, "configured_storage", lambda ctx: new_store(env))
    first = module.page_images(HandlerContext(env["jobs"], claim(env)), env["request"])
    duplicate = env["jobs"].submit(
        "doc.page_images@1", env["request"], "scheduled", context=env["context"]
    )
    assert duplicate["run_id"] == env["run_id"]
    completed = env["jobs"].wait(env["run_id"], 0, context=env["context"])
    assert completed == {"status": "succeeded", "result": first}
    hashes = [p["image_sha_" + s] for p in first["pages"] for s in ("thumb", "view")]
    assert env["db"].execute(
        "SELECT count(*) FROM raw.artifact WHERE sha256=ANY(%s)", (hashes,)
    ).fetchone()[0] == len(set(hashes))
    assert claim(env) is None


def test_page_images_killed_publication(env, monkeypatch):
    from railway_engine.jobs.worker import HandlerContext

    module = importlib.import_module("railway_engine.documents.images.jobs")
    monkeypatch.setattr(module, "configured_storage", lambda ctx: new_store(env))
    current = claim(env)
    complete = env["jobs"].complete

    def killed(*args, **kwargs):
        raise KeyboardInterrupt("synthetic interruption before manifest commit")

    monkeypatch.setattr(env["jobs"], "complete", killed)
    with pytest.raises(KeyboardInterrupt):
        module.page_images(HandlerContext(env["jobs"], current), env["request"])
    assert env["db"].execute(
        "SELECT status,result FROM ops.run WHERE id=%s", (env["run_id"],)
    ).fetchone() == ("running", None)
    assert env["db"].execute("SELECT count(*) FROM doc.page").fetchone()[0] == 0
    before = env["db"].execute("SELECT count(*) FROM raw.artifact").fetchone()[0]
    monkeypatch.setattr(env["jobs"], "complete", complete)
    module.page_images(HandlerContext(env["jobs"], current), env["request"])
    assert (
        env["jobs"].wait(env["run_id"], 0, context=env["context"])["status"]
        == "succeeded"
    )
    assert (
        env["db"].execute("SELECT count(*) FROM raw.artifact").fetchone()[0] == before
    )


def killed_child(dsn, doc_dsn, root, marker, current, request, ready):
    """Kill the real handler while J holds its publication transaction."""
    import psycopg

    from railway_engine.jobs import Jobs
    from railway_engine.jobs.worker import HandlerContext
    from railway_engine.storage import Storage

    module = importlib.import_module("railway_engine.documents.images.jobs")
    module.configured_storage = lambda ctx: Storage(
        root, psycopg.connect(doc_dsn, autocommit=True), mount_marker=marker
    )
    jobs = Jobs(dsn)

    def complete(*args, **kwargs):
        ready.send("at publication")
        ready.recv()  # Parent sends SIGKILL with the transaction still open.

    jobs.complete = complete
    module.page_images(HandlerContext(jobs, current), request)


def test_page_images_sigkill_publication(env, monkeypatch):
    import multiprocessing
    import signal

    from railway_engine.jobs.worker import HandlerContext

    ctx = multiprocessing.get_context("spawn")
    parent, child = ctx.Pipe()
    current = claim(env)
    process = ctx.Process(
        target=killed_child,
        args=(
            env["jobs"].dsn,
            env["doc_dsn"],
            str(env["store"].root),
            str(env["store"].marker),
            current,
            env["request"],
            child,
        ),
    )
    process.start()
    child.close()
    try:
        assert parent.poll(20), "renderer did not reach publication"
        assert parent.recv() == "at publication"
        process.kill()
        process.join(5)
        assert process.exitcode == -signal.SIGKILL
    finally:
        if process.is_alive():
            process.kill()
            process.join(5)
        parent.close()
    assert env["db"].execute(
        "SELECT status,result FROM ops.run WHERE id=%s", (env["run_id"],)
    ).fetchone() == ("running", None)
    count = (
        env["db"]
        .execute("SELECT count(*) FROM raw.artifact WHERE artifact_class='page_image'")
        .fetchone()[0]
    )
    assert count == 6
    env["db"].execute(
        "UPDATE ops.run SET lease_expires_at=clock_timestamp()-interval '1s' WHERE id=%s",
        (env["run_id"],),
    )
    assert env["jobs"].reap() == 1
    env["db"].execute(
        "UPDATE ops.run SET run_after=clock_timestamp() WHERE retry_of_run_id=%s",
        (env["run_id"],),
    )
    retry = claim(env)
    assert retry.run["retry_of_run_id"] == env["run_id"]
    module = importlib.import_module("railway_engine.documents.images.jobs")
    monkeypatch.setattr(module, "configured_storage", lambda ctx: new_store(env))
    module.page_images(HandlerContext(env["jobs"], retry), env["request"])
    assert (
        env["jobs"].wait(env["run_id"], 0, context=env["context"])["status"]
        == "succeeded"
    )
    assert (
        env["db"]
        .execute("SELECT count(*) FROM raw.artifact WHERE artifact_class='page_image'")
        .fetchone()[0]
        == count
    )


def test_renderer_failure_gets_one_retry(env):
    current = claim(env)
    retry_id = env["jobs"].fail(current, "handler_error", retry_after=0)
    assert retry_id is not None
    retry = claim(env)
    assert retry.run["id"] == retry_id and retry.run["attempt"] == 2
    assert env["jobs"].fail(retry, "handler_error", retry_after=0) is None
    assert (
        env["jobs"].wait(env["run_id"], 0, context=env["context"])["status"] == "failed"
    )
    assert claim(env) is None


def test_handler_uses_document_role_connection(env, monkeypatch):
    from railway_engine.jobs.worker import HandlerContext
    module = importlib.import_module("railway_engine.documents.images.jobs")
    monkeypatch.setenv("RAIL_DATABASE_URL", env["doc_dsn"])
    monkeypatch.setenv("RAIL_RAW_ROOT", str(env["store"].root))
    # The production mount marker is patched only for this synthetic drive.
    real_storage = module.Storage
    monkeypatch.setattr(module, "Storage", lambda root, db: real_storage(root, db, mount_marker=env["store"].marker))
    store = module.configured_storage(HandlerContext(env["jobs"], claim(env)))
    try:
        assert store.db.execute("SELECT current_user").fetchone()[0] == "doc_writer"
        with store.open(env["original"]["sha256"], {"purpose":"test", "actor_context":env["actor"]}) as stream:
            assert stream.read(4) == b"%PDF"
    finally:
        store.db.close()
