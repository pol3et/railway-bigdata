"""Small retained publisher fixtures in a disposable rail-shared database."""
import importlib.util
import os
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4
from datetime import datetime, UTC, timedelta

import psycopg
from psycopg.conninfo import make_conninfo
from psycopg.types.json import Jsonb
import pytest

ROOT = Path(__file__).resolve().parents[3]
import sys
sys.path.insert(0, str(ROOT))
from infra.containers.test_support import migrated_test_database


def sql_call(db, name, *args):
    return db.execute('SELECT conv.' + name + '(' + ','.join(['%s'] * len(args)) + ')',
        tuple(Jsonb(x) if isinstance(x, (dict, list)) else x for x in args)).fetchone()[0]


@pytest.fixture(scope='session')
def retained(tmp_path_factory):
    root = tmp_path_factory.mktemp('sv')
    with migrated_test_database(None, 'postgresql://postgres@127.0.0.1:55430/postgres') as url:
        with psycopg.connect(url, autocommit=True) as db:
            # C owns the registry. Until registration lands, apply only this owned migration.
            migration = ROOT / 'db/migrations/0034a_source_target.sql'
            if migration.exists() and not db.execute("SELECT to_regprocedure('conv.stream_source_target(jsonb,uuid,uuid,uuid,uuid,uuid)')").fetchone()[0]:
                with db.transaction(): db.execute(migration.read_text())
            spec = importlib.util.spec_from_file_location('sv_k_helpers', ROOT / 'db/tests/K/helpers.py')
            helpers = importlib.util.module_from_spec(spec); spec.loader.exec_module(helpers)
            helpers.publish_sources(db, root)
            c = dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
                user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]))
            boot = sql_call(db, 'stream_bootstrap', c, dict(client_request_id=str(uuid4()), title='SV retained fixtures'))
            c['conversation_id'] = boot['conversation_id']
            req = dict(conversation_id=c['conversation_id'], client_request_id=str(uuid4()), message=dict(id=str(uuid4()),text='SV test'), selection=[], answer_to=None, report_id=boot['report_id'])
            admission = sql_call(db, 'stream_admit', c, req, datetime.now(UTC)+timedelta(seconds=45))
            c = admission['context']
            ids = [r[0] for r in db.execute("SELECT id FROM core.record WHERE kind='observation'").fetchall()]
            captures = db.execute('SELECT agent_v.record_captures(%s::uuid[])', (ids,)).fetchone()[0]
            db.execute("""INSERT INTO serve.derived_result(workspace_id,handle,conversation_id,agent_run_id,kind,normalised_args,source_asof,source_time_basis,system_asof,engine,engine_version,status,output,render_tables,row_count,input_manifest_digest,output_digest)
              VALUES (%s,%s,%s,%s,'stats_query','{}',now(),'captured_at',now(),'postgres','sv-fixture','success','{}',%s,%s,%s,%s)""",
              (c['workspace_id'], 'h_'+uuid4().hex, c['conversation_id'], c['agent_run_id'], Jsonb({'captures':captures}), len(captures), '0'*64, '1'*64))
            sql_call(db, 'stream_finish', c, dict(data=dict(status='completed',finish_reason='test',widget_ids=[],latency_ms=0,first_widget_ms=None,spend_micros=0,budget='settled')))
            yield SimpleNamespace(url=url, root=root, context=c, captures=captures, report=boot['report_id'], db=db,
                api_url=make_conninfo(url, options='-c role=app_rw'), reader_url=make_conninfo(url, options='-c role=rail_record_reader'))


def target_for(retained, capture=None):
    capture = capture or next(c for c in retained.captures if c['selector']['row_ordinal'] > 0)
    return dict(run_id=retained.context['agent_run_id'], **{k:capture[k] for k in ('evidence_id','edition_id','reading_id','fetch_id','artifact_sha')})


@pytest.fixture
def configured(retained, monkeypatch):
    monkeypatch.setenv('RAIL_RAW_ROOT', str(retained.root/'raw'))
    monkeypatch.setenv('RAIL_EXTERNAL_DRIVE_MARKER', str(retained.root/'README.md'))
    monkeypatch.setenv('RAIL_EVIDENCE_DATABASE_URL', retained.reader_url)
    return retained
