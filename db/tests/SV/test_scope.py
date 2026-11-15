from copy import deepcopy
from uuid import uuid4

import psycopg
import pytest
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from tests.engine.SV.conftest import retained, sql_call, target_for


def resolve(db, c, t):
    return sql_call(db, 'stream_source_target', c, *(t[k] for k in ('run_id','evidence_id','edition_id','reading_id','fetch_id')))


def test_target_is_scoped_and_pinned(retained):
    t = target_for(retained)
    with psycopg.connect(retained.api_url, autocommit=True) as db:
        result = resolve(db, retained.context, t)
        assert result['capture']['artifact_sha'] == t['artifact_sha']
        assert result['display'] == 'full'
        assert result['retention'] == 'original_bytes'
        assert result['artifact']['sha256'] == t['artifact_sha']
        assert result['capture']['fetch_id'] == t['fetch_id']
        for key in ('run_id','evidence_id','edition_id','reading_id','fetch_id'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                resolve(db, retained.context, t | {key:str(uuid4())})
        for key in ('workspace_id','user_id'):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                resolve(db, retained.context | {key:str(uuid4())}, t)
        with pytest.raises(psycopg.errors.InsufficientPrivilege): db.execute('SELECT * FROM raw.artifact')
        with pytest.raises(psycopg.errors.InsufficientPrivilege): db.execute('SELECT * FROM raw.evidence')
    with psycopg.connect(retained.reader_url, autocommit=True) as db:
        with pytest.raises(psycopg.errors.InsufficientPrivilege): resolve(db, retained.context, t)


def test_resolver_keeps_saved_fetch_after_repeat_capture(retained):
    t = target_for(retained)
    with retained.db.transaction(force_rollback=True):
        retained.db.execute("""INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha)
            SELECT source_id,request_key,requested_uri,request,trigger,capture_kind,'unchanged',artifact_sha FROM raw.fetch WHERE id=%s""", (t['fetch_id'],))
        result = resolve(retained.db, retained.context, t)
        assert result['capture']['reading_id'] == t['reading_id']
        assert result['capture']['fetch_id'] == t['fetch_id']
