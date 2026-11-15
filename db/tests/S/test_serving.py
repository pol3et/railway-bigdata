"""Synthetic SQL behavior tests: scope, snapshots, real permissions and atomicity."""
from contextlib import contextmanager
from uuid import uuid4
import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb
import pytest


@contextmanager
def role(db, name):
    db.execute(sql.SQL('SET LOCAL ROLE {}').format(sql.Identifier(name)))
    try:
        yield
    finally:
        db.execute('RESET ROLE')


@contextmanager
def refused(db, error=psycopg.errors.InsufficientPrivilege):
    with pytest.raises(error):
        with db.transaction():
            yield


def insert(db, table, **values):
    return db.execute(sql.SQL('INSERT INTO {} ({}) VALUES ({}) RETURNING id').format(
        sql.Identifier(*table.split('.')), sql.SQL(',').join(map(sql.Identifier, values)),
        sql.SQL(',').join(sql.Placeholder() for _ in values)), tuple(values.values())).fetchone()[0]


def call(db, name, *args):
    return db.execute(sql.SQL('SELECT {}({})').format(sql.Identifier(*name.split('.')),
        sql.SQL(',').join(sql.Placeholder() for _ in args)),
        tuple(Jsonb(x) if isinstance(x, (dict, list)) else x for x in args)).fetchone()[0]


@pytest.fixture
def context(db):
    ws = insert(db, 'app.workspace', slug='s-'+uuid4().hex, name='S synthetic', kind='test')
    user = insert(db, 'app.user_account', display_name='S synthetic', platform_role='editor')
    conversation = insert(db, 'conv.conversation', workspace_id=ws, created_by=user, title='S')
    return dict(workspace_id=str(ws), user_id=str(user), conversation_id=str(conversation),
        agent_run_id=None, task_id=None, turn_id=None, tool_call_id=None,
        idempotency_key=str(uuid4()), origin='control', base_version=None, task=None,
        source_asof='2026-11-15T00:00:00Z', system_asof='2026-11-15T00:00:00Z')


def result_payload(rows=None):
    return dict(kind='stats_query', normalised_args={}, source_time_basis='captured',
        engine_version='synthetic/1', columns=[], status='success', output=rows or [],
        row_count=len(rows or []), coverage={}, warnings=[], catalog_refs=[], render_tables={})


def save(db, ctx, rows=None, lineage=None):
    with role(db, 'rail_result_writer'):
        return call(db, 'serve.save_result', ctx, result_payload(rows), lineage or [])


def read(db, ctx, handle, offset=0, limit=10000):
    with role(db, 'rail_result_reader'):
        return call(db, 'serve.read_result', ctx, handle, offset, limit)


def widget(db, ctx):
    with role(db, 'rail_widget_writer'):
        return call(db, 'serve.create_widget', ctx, 'Synthetic widget')


def version_payload(**changes):
    payload = dict(edit_id=str(uuid4()), actor='user', summary='Synthetic edit',
        spec={'version':2, 'title':'Synthetic'}, schema_version=2, spec_hash='a'*64,
        data_hash='b'*64, metadata_hash='c'*64, operations=[], inverse_operations=[],
        coupled_updates=[], item_changes=[], reverts=[], diagnostics=[], result_id=None)
    payload.update(changes)
    return payload


def append(db, ctx, wid, base, payload):
    with role(db, 'rail_widget_writer'):
        return call(db, 'serve.append_widget_version', ctx, wid, base, payload)


def test_foreign_handle_refused(db, context):
    saved = save(db, context, [{'value':'10263'}])
    foreign = dict(context, workspace_id=str(uuid4()))
    with refused(db):
        read(db, foreign, saved['handle'])
    assert read(db, context, saved['handle'])['data'] == [{'value':'10263'}]


def test_foreign_conversation_handle_refused(db, context):
    saved = save(db, context)
    foreign = dict(context, conversation_id=str(insert(db, 'conv.conversation',
        workspace_id=context['workspace_id'], created_by=context['user_id'], title='Other')))
    with refused(db):
        read(db, foreign, saved['handle'])


def test_stale_widget_base_changes_nothing(db, context):
    wid = widget(db, context)
    first = append(db, context, wid, 0, version_payload())
    with refused(db, psycopg.errors.SerializationFailure):
        append(db, dict(context, idempotency_key=str(uuid4())), wid, 0, version_payload())
    assert db.execute('SELECT version,widget_version_id FROM serve.widget_version').fetchall() == [(1, uuid_from(first['widget_version_id']))]


def uuid_from(value):
    from uuid import UUID
    return UUID(value)


def test_same_call_returns_same_version(db, context):
    wid, payload = widget(db, context), version_payload()
    first = append(db, context, wid, 0, payload)
    assert append(db, context, wid, 0, payload) == first
    assert db.execute('SELECT count(*) FROM serve.widget_version').fetchone()[0] == 1
    with refused(db, psycopg.errors.InvalidParameterValue):
        append(db, context, wid, 0, dict(payload, summary='Different retry'))


def test_saved_report_stays_pinned(db, context):
    saved = save(db, context, [{'value':'100.00'}])
    wid = widget(db, context)
    append(db, context, wid, 0, version_payload(result_id=saved['id']))
    with role(db, 'app_rw'):
        rid = call(db, 'serve.create_report', context, 'Pinned report')
        call(db, 'serve.save_report_version', context, rid, 0,
             {'actor':'user','origin':'control','name':'First','note':None,'links':[]},
             [{'item_key':'w','kind':'widget','widget_id':str(wid),'widget_version':1,
               'layout':{'desktop':{'x':0,'y':0,'w':6,'h':4}}, 'settings':{},'payload':{}}])
    append(db, dict(context, idempotency_key=str(uuid4())), wid, 1, version_payload())
    with role(db, 'app_rw'):
        report = call(db, 'serve.read_report', context, rid, 1)
    assert report['items'][0]['widget_version'] == 1
    assert report['items'][0]['layout']['desktop']['w'] == 6
    assert read(db, context, saved['handle'])['data'] == [{'value':'100.00'}]


def test_admin_read_only(db):
    with role(db, 'admin_ro'):
        assert db.execute('SELECT count(*) FROM admin.v_tables').fetchone()[0] == 80
        for name, in db.execute("SELECT viewname FROM pg_views WHERE schemaname='admin'").fetchall():
            db.execute(sql.SQL('SELECT * FROM admin.{} LIMIT 1').format(sql.Identifier(name)))
        for statement in ('UPDATE conv.conversation SET title=title',
                          "INSERT INTO app.workspace(slug,name,kind) VALUES ('bad','bad','test')",
                          'DELETE FROM serve.derived_result'):
            with refused(db):
                db.execute(statement)


@pytest.mark.parametrize('reader,view,base', [
    ('rail_catalog_reader','catalog_entries','catalog.metric'),
    ('rail_stats_reader','observations','stats.observation'),
    ('rail_record_reader','records','core.record'),
    ('rail_document_reader','passages','doc.passage'),
])
def test_reader_cannot_read_base_tables(db, reader, view, base):
    with role(db, reader):
        db.execute(sql.SQL('SELECT * FROM agent_v.{} LIMIT 1').format(sql.Identifier(view)))
        with refused(db):
            db.execute(sql.SQL('SELECT * FROM {}').format(sql.Identifier(*base.split('.'))))
        with refused(db):
            db.execute('SELECT * FROM serve.derived_result')


def test_result_pages_every_row_without_trimming(db, context):
    rows = [{'row':str(n),'value':'123456789.001'} for n in range(10017)]
    saved = save(db, context, rows)
    one = read(db, context, saved['handle'], 0, 10000)
    two = read(db, context, saved['handle'], one['next_offset'], 10000)
    assert one['row_count'] == 10017 and not one['complete']
    assert two['complete'] and two['next_offset'] is None
    assert one['data'] + two['data'] == rows
    with refused(db, psycopg.errors.InvalidParameterValue):
        read(db, context, saved['handle'], -1)


def test_result_count_and_lineage_failure_are_atomic(db, context):
    with role(db, 'rail_result_writer'):
        with refused(db, psycopg.errors.InvalidParameterValue):
            call(db,'serve.save_result',context,dict(result_payload([{'x':'1'}]),row_count=2),[])
        with refused(db, psycopg.errors.ForeignKeyViolation):
            call(db,'serve.save_result',context,result_payload([{'x':'1'}]),
                [{'output_row_key':'0','output_column':'x','input_record_id':str(uuid4()),'role':'value'}])
    assert db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0] == 0


def test_write_roles_have_no_direct_table_writes(db):
    for name in ('rail_result_writer','rail_widget_writer','app_rw','rail_agent_writer','rail_fetch_requester'):
        with role(db,name):
            with refused(db):
                db.execute("INSERT INTO conv.conversation(workspace_id,created_by,title) VALUES (NULL,NULL,'bad')")
            with refused(db):
                db.execute('DELETE FROM core.record')
    with role(db,'rail_step_runner'):
        db.execute('CREATE TEMP TABLE s_step (value numeric)')
        db.execute('INSERT INTO s_step VALUES (103999881.54)')
        assert str(db.execute('SELECT value FROM s_step').fetchone()[0]) == '103999881.54'
        with refused(db):
            db.execute('CREATE TABLE public.bad (id int)')


def test_closed_payload_rejects_scope_injection(db, context):
    with role(db,'rail_result_writer'):
        with refused(db,psycopg.errors.InvalidParameterValue):
            call(db,'serve.save_result',context,dict(result_payload(),workspace_id=str(uuid4())),[])


def test_feedback_pins_and_clear_append(db, context):
    with role(db,'app_rw'):
        message = call(db,'conv.append_message',context,{'role':'user','parts':[], 'client_request_id':'request'})
        payload = dict(message_id=message['id'],polarity='dislike',reason_tags=['wrong_value'],text='Check',
            target_kind='message',target_id=message['id'],widget_versions_shown=[])
        call(db,'conv.record_feedback',context,payload)
        call(db,'conv.record_feedback',context,dict(payload,polarity='cleared'))
    assert db.execute('SELECT count(*) FROM conv.feedback').fetchone()[0] == 2
    with role(db,'admin_ro'):
        assert db.execute('SELECT polarity FROM admin.v_feedback').fetchone()[0] == 'cleared'
    with role(db,'app_rw'):
        with refused(db,psycopg.errors.InvalidParameterValue):
            call(db,'conv.record_feedback',context,dict(payload,target_id=str(uuid4())))


def test_fetch_requires_registered_link_and_scopes_retries(db, context):
    with role(db,'rail_fetch_requester'):
        with refused(db):
            call(db,'acq.request_fetch',context,uuid4(),uuid4(),'Synthetic')
    link = db.execute("INSERT INTO acq.link_ref(url,host,origin) VALUES ('https://example.org/a','example.org','registry_candidate') RETURNING link_id").fetchone()[0]
    request_id = uuid4()
    with role(db,'rail_fetch_requester'):
        result = call(db,'acq.request_fetch',context,link,request_id,'Synthetic')
        assert result == call(db,'acq.request_fetch',context,link,request_id,'Synthetic')
        assert result['refusal_code'] == 'processor_unavailable'
        with refused(db):
            call(db,'acq.fetch_status',dict(context,workspace_id=str(uuid4())),request_id)
