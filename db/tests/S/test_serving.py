"""Synthetic SQL behavior tests: scope, snapshots, real permissions and atomicity."""
import json
from pathlib import Path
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
        with db.transaction():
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
    assert db.execute('SELECT version,widget_version_id FROM serve.widget_version WHERE widget_id=%s',(wid,)).fetchall() == [(1, uuid_from(first['widget_version_id']))]


def uuid_from(value):
    from uuid import UUID
    return UUID(value)


def test_same_call_returns_same_version(db, context):
    wid, payload = widget(db, context), version_payload()
    first = append(db, context, wid, 0, payload)
    assert append(db, context, wid, 0, payload) == first
    assert db.execute('SELECT count(*) FROM serve.widget_version WHERE widget_id=%s',(wid,)).fetchone()[0] == 1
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
        manifest = json.loads((Path(__file__).resolve().parents[3] / "contracts/migrations.json").read_text())
        assert db.execute('SELECT count(*) FROM admin.v_tables').fetchone()[0] == manifest['business_table_count']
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
        message = call(db,'conv.append_user_message',context,{'role':'user','parts':[], 'client_request_id':'request'})
        payload = dict(message_id=message['id'],polarity='dislike',reason_tags=['wrong_number'],text='Check',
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


def test_result_retry_is_idempotent(db,context):
    first=save(db,context,[{'x':'100'}])
    assert save(db,context,[{'x':'100'}])==first
    with refused(db,psycopg.errors.InvalidParameterValue):
        save(db,context,[{'x':'98'}])


def test_turn_tool_attempts_and_finish(db,context):
    ctx=dict(context,task_id=str(uuid4()),turn_id=None)
    with role(db,'rail_agent_writer'):
        message=call(db,'conv.append_message',ctx,{'role':'user','parts':[],'client_request_id':'turn'})
        payload=dict(trigger_message_id=message['id'],client_request_id='turn',model_profile='synthetic',
            prompt_profile='evidence',budget_profile='standard',prompt_manifest_version='test',runtime_version='test')
        run=call(db,'conv.start_run',ctx,payload)
        assert call(db,'conv.start_run',ctx,payload)==run
        ctx.update(agent_run_id=run['id'],turn_id=ctx['task_id'])
        attempt=dict(seq=1,attempt_no=1,mcp_server='rail-evidence',tool_name='stats_query',contract_version='1',args={},allowed=True,status='ok')
        tool=call(db,'conv.record_tool_call',ctx,attempt)
        assert call(db,'conv.record_tool_call',ctx,attempt)==tool
        final=call(db,'conv.append_message',ctx,{'role':'assistant','parts':[],'client_request_id':'answer'})
        done=call(db,'conv.finish_run',ctx,uuid_from(run['id']),{'status':'completed','final_message_id':final['id'],'totals':{'calls':1}})
        assert done['finished_at'] and done['status']=='completed'
        assert call(db,'conv.finish_run',ctx,uuid_from(run['id']),{'status':'completed'})==done
        with refused(db,psycopg.errors.InvalidParameterValue):
            call(db,'conv.finish_run',ctx,uuid_from(run['id']),{'status':'failed'})
    assert db.execute('SELECT count(*) FROM conv.tool_call').fetchone()[0]==1


def test_all_role_views_are_readable(db):
    surfaces={
        'rail_catalog_reader':['catalog_entries','bindings','binding_coverage','aliases'],
        'rail_stats_reader':['observations','catalog_entries','bindings','binding_coverage'],
        'rail_record_reader':['records','statements','money_flows','assertions','evidence'],
        'rail_document_reader':['chunks','chunk_passages','chunk_embeddings','passages','pages','tables','table_cells','figures','evidence'],
    }
    for r,views in surfaces.items():
        with role(db,r):
            for view in views:
                db.execute(sql.SQL('SELECT * FROM agent_v.{} LIMIT 1').format(sql.Identifier(view)))


def test_fetch_registered_processor_enqueues_once(db,context):
    from .test_views import processor
    processor(db,'acq.fetch@1')
    link=db.execute("INSERT INTO acq.link_ref(url,host,origin) VALUES ('https://example.org/a','example.org','registry_candidate') RETURNING link_id").fetchone()[0]
    with role(db,'rail_fetch_requester'):
        request_id=uuid4()
        result=call(db,'acq.request_fetch',context,link,request_id,'Requested')
        assert result==call(db,'acq.request_fetch',context,link,request_id,'Requested')
        status=call(db,'acq.fetch_status',context,request_id)
        assert status['run_status']=='queued' and status['refusal_code'] is None
    assert db.execute('SELECT count(*) FROM ops.run').fetchone()[0]==1
    assert db.execute('SELECT count(*) FROM ops.run_event').fetchone()[0]==1


def test_lineage_roundtrip_keeps_transitive_roles(db,context):
    from .test_views import Publication
    f=Publication(db)
    row=f.record('entity',{'entity_type':'project'})
    f.publish([row])
    rec=row['id']
    inputs=[{'output_row_key':'0','output_column':'value','input_record_id':str(rec),'role':r} for r in ('value','base','member','endpoint','selection_context')]
    saved=save(db,context,[{'value':'100'}],inputs)
    with role(db,'rail_result_reader'):
        lineage=call(db,'serve.result_lineage',context,saved['handle'])
    assert {i['role'] for i in lineage}=={i['role'] for i in inputs}


def test_foreign_version_result_and_report_item_roll_back(db,context):
    other=dict(context,conversation_id=str(insert(db,'conv.conversation',workspace_id=context['workspace_id'],created_by=context['user_id'],title='Other')))
    saved=save(db,other,[{'x':'1'}])
    wid=widget(db,context)
    with refused(db):
        append(db,context,wid,0,version_payload(result_id=saved['id']))
    with role(db,'app_rw'):
        rid=call(db,'serve.create_report',context,'Empty')
        with refused(db,psycopg.errors.ForeignKeyViolation):
            call(db,'serve.save_report_version',context,rid,0,{'actor':'user','origin':'control'},
                [{'item_key':'bad','kind':'widget','widget_id':str(uuid4()),'widget_version':1}])
    assert db.execute('SELECT count(*) FROM serve.report_version').fetchone()[0]==0
    assert db.execute('SELECT count(*) FROM serve.widget_version').fetchone()[0]==0


def test_concurrent_widget_writers_one_wins(migrated_database,context,db):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    wid=widget(db,context)
    db.commit()
    barrier=Barrier(2)
    def worker():
        with psycopg.connect(**dict(migrated_database,autocommit=False)) as conn:
            barrier.wait(timeout=5)
            try:
                v=append(conn,context,wid,0,version_payload())
                conn.commit()
                return v['version']
            except psycopg.errors.SerializationFailure:
                conn.rollback()
                return 'stale'
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:worker(),range(2)))
    assert sorted(results,key=str)==[1,'stale']


def test_empty_mutations_and_private_helpers_refused(db):
    for r in ('app_rw','admin_ro','rail_result_writer','rail_widget_writer','rail_agent_writer'):
        with role(db,r):
            for statement in ('DELETE FROM serve.widget_version','UPDATE conv.agent_run SET status=status','TRUNCATE serve.report_item',"SELECT serve._insert('conv.message','{}')"):
                with refused(db): db.execute(statement)


def test_logged_revoke_and_trash(db,context):
    saved=save(db,context)
    admin_id=db.execute("SELECT id FROM app.user_account WHERE platform_role='admin' ORDER BY id LIMIT 1").fetchone()[0]
    ctx=dict(context,user_id=str(admin_id))
    request=uuid4()
    with role(db,'admin_ops'):
        action=call(db,'admin.revoke_handle',ctx,saved['handle'],request,'Synthetic check')
        assert action==call(db,'admin.revoke_handle',ctx,saved['handle'],request,'Synthetic check')
    with refused(db): read(db,context,saved['handle'])
    with role(db,'admin_ops'):
        request2=uuid4()
        action=call(db,'admin.trash_conversation',ctx,uuid_from(context['conversation_id']),request2,'Synthetic check')
        assert action==call(db,'admin.trash_conversation',ctx,uuid_from(context['conversation_id']),request2,'Synthetic check')
    # G's policy seed is unrelated; these two request IDs must each audit once.
    assert db.execute('SELECT count(*) FROM ops.admin_action WHERE request_id IN (%s,%s)',(request,request2)).fetchone()[0]==2
    assert db.execute('SELECT status FROM conv.conversation WHERE id=%s',(context['conversation_id'],)).fetchone()[0]=='trashed'
    assert db.execute('SELECT count(*) FROM serve.derived_result WHERE id=%s',(saved['id'],)).fetchone()[0]==1


def test_oversized_page_is_explicitly_continued(db,context):
    rows=[{'text':'x'*900000,'row':str(i)} for i in range(3)]
    saved=save(db,context,rows)
    first=read(db,context,saved['handle'])
    assert first['page_count']==2 and first['next_offset']==2 and not first['complete']
    assert first['data']+read(db,context,saved['handle'],2)['data']==rows


def test_stored_handle_limit_is_not_silent_trimming(db,context):
    with refused(db,psycopg.errors.CheckViolation):
        save(db,context,[{'x':'1'}]*50001)
    assert db.execute('SELECT count(*) FROM serve.derived_result WHERE conversation_id=%s',(context['conversation_id'],)).fetchone()[0]==0


def test_view_owner_cannot_write_and_functions_have_fixed_search_path(db):
    with role(db,'view_owner'):
        with refused(db): db.execute("INSERT INTO conv.conversation(workspace_id,created_by,title) VALUES (NULL,NULL,'bad')")
    rows=db.execute("""SELECT n.nspname,p.proname,p.proconfig,pg_get_userbyid(p.proowner) FROM pg_proc p
        JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname IN ('serve','conv','agent_v') AND p.prosecdef""").fetchall()
    assert rows
    for schema,name,config,owner in rows:
        assert 'search_path=pg_catalog, pg_temp' in config,(schema,name,config)
        assert owner in ('data_owner','view_owner')


def test_reordered_retry_payload_is_not_silently_accepted(db,context):
    wid=widget(db,context)
    payload=version_payload(operations=[{'op':'first'},{'op':'second'}])
    append(db,context,wid,0,payload)
    with refused(db,psycopg.errors.InvalidParameterValue):
        append(db,context,wid,0,dict(payload,operations=list(reversed(payload['operations']))))


def test_serving_python_facade_uses_real_database(db,context):
    import sys
    from pathlib import Path
    sys.path.insert(0,str(Path(__file__).resolve().parents[3]/'src'))
    from railway_engine.db.serving import ServingStore
    with role(db,'rail_result_writer'):
        saved=ServingStore(db).save_result(context,result_payload([{'x':'1.01'}]),[])
    with role(db,'rail_result_reader'):
        reopened=ServingStore(db).read_result(context,saved['handle'])
    assert reopened['data']==[{'x':'1.01'}]


def test_web_role_cannot_forge_assistant_message(db,context):
    with role(db,'app_rw'):
        with refused(db):
            call(db,'conv.append_message',context,{'role':'assistant','parts':[],'client_request_id':'forged'})


def test_result_retry_after_revocation_is_refused(db,context):
    saved=save(db,context,[{'x':'1'}])
    admin_id=db.execute("SELECT id FROM app.user_account WHERE platform_role='admin' LIMIT 1").fetchone()[0]
    with role(db,'admin_ops'):
        call(db,'admin.revoke_handle',dict(context,user_id=str(admin_id)),saved['handle'],uuid4(),'Synthetic')
    with refused(db): save(db,context,[{'x':'1'}])


def test_signal_writer_is_scoped_and_bounded(db,context):
    with role(db,'rail_agent_writer'):
        message=call(db,'conv.append_message',context,{'role':'user','parts':[],'client_request_id':'signal'})
        payload={'name':'data.link_unreviewed','message_id':message['id'],'details':{'reason':'Synthetic unresolved link'}}
        signal=call(db,'conv.record_signal',context,payload)
        assert call(db,'conv.record_signal',context,payload)==signal
        with refused(db,psycopg.errors.InvalidParameterValue):
            call(db,'conv.record_signal',context,dict(payload,name='invented.signal'))
        with refused(db):
            call(db,'conv.record_signal',context,dict(payload,message_id=str(uuid4())))


def test_job_role_can_change_only_operational_columns(db,context):
    from .test_views import processor
    processor(db,'acq.fetch@1')
    link=db.execute("INSERT INTO acq.link_ref(url,host,origin) VALUES ('https://example.org/b','example.org','registry_candidate') RETURNING link_id").fetchone()[0]
    with role(db,'rail_fetch_requester'):
        request=call(db,'acq.request_fetch',context,link,uuid4(),'Synthetic')
    with role(db,'job_runner'):
        db.execute("UPDATE ops.run SET status='running',started_at=clock_timestamp() WHERE id=%s",(request['root_run_id'],))
        with refused(db): db.execute("UPDATE ops.run SET payload='{}'")
        with refused(db): db.execute('SELECT * FROM ops.spend_entry')


def test_feedback_rejects_unknown_reason_tag(db,context):
    with role(db,'app_rw'):
        message=call(db,'conv.append_user_message',context,{'role':'user','parts':[],'client_request_id':'reason'})
        with refused(db,psycopg.errors.InvalidParameterValue):
            call(db,'conv.record_feedback',context,{'message_id':message['id'],'polarity':'dislike','target_kind':'message',
                'target_id':message['id'],'widget_versions_shown':[],'reason_tags':['made_up']})
