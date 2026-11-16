import importlib
import importlib.util
import os
from types import SimpleNamespace
from uuid import uuid4

import psycopg
import pytest
from railway_engine.jobs import Claim, Jobs
from railway_engine.jobs.worker import HandlerContext


def test_worker_capabilities_exist(jobs):
    with jobs.connection() as db:
        rows = db.execute("SELECT rolname,rolsuper,rolcanlogin FROM pg_roles WHERE rolname=ANY(%s)", (['rail_worker_acq','rail_worker_doc','rail_worker_review','rail_fetch_host'],)).fetchall()
    assert len(rows) == 4
    assert not any(r['rolsuper'] or r['rolcanlogin'] for r in rows)


def test_scoped_writer_restores_ledger(jobs, login):
    assert hasattr(HandlerContext, 'writer'), 'missing scoped writer context'
    dsn = login('rail_worker_acq')
    scoped = Jobs(dsn)
    ctx = HandlerContext(scoped, SimpleNamespace(processor={'owner_role':'acq_writer'}))
    with scoped.connection() as db, db.transaction():
        before = db.execute('SELECT current_user AS role').fetchone()['role']
        with ctx.writer(db):
            assert db.execute('SELECT current_user AS role').fetchone()['role'] == 'acq_writer'
        assert db.execute('SELECT current_user AS role').fetchone()['role'] == before
    with Jobs(login('job_runner')).connection() as db, db.transaction():
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with ctx.writer(db):
                pass


def test_child_factory_storage_and_context(jobs, login, identity, monkeypatch, tmp_path):
    assert importlib.util.find_spec('railway_engine.jobs.components'), 'missing child composition'
    from railway_engine.jobs.components import handler_context
    raw = tmp_path / 'raw'; raw.mkdir()
    marker = tmp_path / 'README.md'; marker.touch()
    monkeypatch.setenv('RAIL_RAW_ROOT', str(raw))
    monkeypatch.setenv('RAIL_EXTERNAL_DRIVE_MARKER', str(marker))
    monkeypatch.setenv('RAIL_REVIEW_WORKER_DATABASE_URL', login('rail_worker_review'))
    claim = Claim(dict(workspace_id=identity.workspace_id, request_id=identity.request_id,
                       requested_by_user_id=identity.user_id, conversation_id=None, agent_run_id=None,
                       turn_id=None, root_run_id=uuid4()), {'owner_role':'review_writer'}, 'test')
    with handler_context(jobs, claim) as ctx:
        store = ctx.storage
        assert ctx.request == identity.__class__(identity.workspace_id, identity.request_id, identity.user_id, root_run_id=claim.run['root_run_id'])
        assert store.root == raw
        assert not store.db.closed
        assert store.db.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0] is False
    assert store.db.closed


def test_spawned_intake_valid_duplicate_and_invalid(jobs, identity, monkeypatch, tmp_path):
    import sys
    from pathlib import Path
    sys.path.insert(0,str(Path(__file__).parent))
    from smoke import intake, scoped_environment
    from railway_engine.jobs.bootstrap import setup
    setup(jobs)
    root=tmp_path/'raw';root.mkdir()
    marker=tmp_path/'README.md';marker.touch()
    monkeypatch.setenv('RAIL_RAW_ROOT',str(root));monkeypatch.setenv('RAIL_EXTERNAL_DRIVE_MARKER',str(marker))
    with scoped_environment(jobs) as env:
        for key,value in env.items(): monkeypatch.setenv(key,value)
        for case in (None,'empty','invalid','wrong_bundle','oversize','partial','wrong_actor','wrong_role'):
            intake(jobs,identity,case)


def test_child_factory_rejects_superuser(jobs, identity, monkeypatch, tmp_path):
    from railway_engine.jobs.components import handler_context
    monkeypatch.setenv('RAIL_REVIEW_WORKER_DATABASE_URL',jobs.dsn)
    root=tmp_path/'raw';root.mkdir();marker=tmp_path/'README.md';marker.touch()
    monkeypatch.setenv('RAIL_RAW_ROOT',str(root));monkeypatch.setenv('RAIL_EXTERNAL_DRIVE_MARKER',str(marker))
    claim=SimpleNamespace(processor={'owner_role':'review_writer'})
    with pytest.raises(PermissionError):
        with handler_context(jobs,claim): pass
