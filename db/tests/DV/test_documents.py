"""Local saved-target SQL fixture; evpub/G5-frozen acceptance remains stage 2."""
from uuid import uuid4
import pytest
import psycopg
from tests.engine.DV.conftest import database_url,document_db


def resolve(f,target=None,scope=None):
    return f.call('stream_document_target',scope or f.scope,target or f.target)


def test_only_cited_targets_and_completed_runs_can_open(document_db):
    f=document_db
    with f.db.transaction(force_rollback=True):
        with pytest.raises(psycopg.errors.InsufficientPrivilege): resolve(f)
    f.cite()
    with f.db.transaction(force_rollback=True):
        f.db.execute('SET LOCAL ROLE app_rw')
        value=resolve(f)
        assert value['window']==f.window and value['resolution']['quote_exact']==f.window['text']
        assert {a['sha256'] for a in value['artifacts']}=={f.original,f.image}
    f.call('stream_finish',f.context,dict(data=dict(status='completed',finish_reason='test',widget_ids=[],latency_ms=0,first_widget_ms=None,spend_micros=0,budget='settled')))
    assert resolve(f)==value


@pytest.mark.parametrize('change',['workspace','user','run','passage','evidence','handle','span','extra'])
def test_foreign_or_unread_target_denied(document_db,change):
    f=document_db;f.cite();target=dict(f.target);scope=dict(f.scope)
    if change in ('workspace','user'): scope[change+'_id']=str(uuid4())
    elif change=='handle':target['read_handle']='h_'+uuid4().hex
    elif change=='span':target['end']+=1
    elif change=='extra':target['path']='somewhere'
    else:target[change+'_id']=str(uuid4())
    with f.db.transaction(force_rollback=True):
        with pytest.raises((psycopg.errors.InsufficientPrivilege,psycopg.errors.InvalidParameterValue)):
            resolve(f,target,scope)


def test_narrow_access_and_role_grants(document_db):
    f=document_db;f.cite()
    with f.db.transaction(force_rollback=True):
        f.db.execute('SET LOCAL ROLE app_rw')
        assert f.call('stream_document_access',f.scope,f.target,f.image)
        assert f.db.execute("SELECT has_table_privilege(current_user,(SELECT oid FROM pg_class WHERE relname='passage'),'SELECT')").fetchone()[0] is False
        assert f.db.execute("SELECT has_function_privilege(current_user,'raw.storage_lock(text)','EXECUTE')").fetchone()[0] is True
        assert f.db.execute("SELECT has_function_privilege(current_user,'raw.storage_register(jsonb)','EXECUTE')").fetchone()[0] is False
    with f.db.transaction(force_rollback=True):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):f.call('stream_document_access',f.scope,f.target,'f'*64)
    with f.db.transaction(force_rollback=True):
        f.db.execute('SET LOCAL ROLE rail_document_reader')
        with pytest.raises(psycopg.errors.InsufficientPrivilege):resolve(f)
    rows=f.db.execute("SELECT r.rolname,p.prosecdef,p.proconfig,has_function_privilege('public',p.oid,'EXECUTE') FROM pg_proc p JOIN pg_roles r ON r.oid=p.proowner WHERE p.proname IN ('stream_document_target','stream_document_access')").fetchall()
    assert len(rows)==2 and all(row[0]=='data_owner' and row[1] and 'search_path=pg_catalog, pg_temp' in row[2] and not row[3] for row in rows)


@pytest.mark.parametrize('document_db',['task_id','evidence_manifest_sha'],indirect=True)
def test_incomplete_read_fence_denied(document_db):
    f=document_db;f.cite()
    with pytest.raises(psycopg.errors.InsufficientPrivilege):resolve(f)


def test_unchecked_answer_cannot_authorize_bytes(document_db):
    f=document_db;f.cite(None)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):resolve(f)


def test_committed_cited_passage_widget_can_open(document_db):
    f=document_db;f.cite_widget()
    assert resolve(f)['resolution']['quote_exact']==f.window['text']


@pytest.mark.parametrize('change',[dict(version=2),dict(quote='changed text'),dict(source_handle='h_'+'0'*32)])
def test_wrong_widget_version_text_or_handle_denied(document_db,change):
    f=document_db;f.cite_widget(**change)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):resolve(f)
