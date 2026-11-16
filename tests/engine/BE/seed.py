"""Labelled synthetic saved fixtures. Never call against a shared server database."""
import json
import os
from uuid import uuid4
import psycopg
from psycopg.types.json import Jsonb
from railway_engine.widgets.versions import WidgetVersions
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.api.stream.widget_actions import stream_widget
from tests.engine.W.helpers import Harness,col,create


def seed(database_url,*,fixture='synthetic-five-views'):
    if fixture!='synthetic-five-views':raise ValueError('Unknown fixture')
    with psycopg.connect(database_url,autocommit=True) as db,db.transaction():
        h=Harness(db)
        if os.environ.get('RAIL_DEMO_WORKSPACE_ID'):
            h.context.update(workspace_id=os.environ['RAIL_DEMO_WORKSPACE_ID'],user_id=os.environ['RAIL_DEMO_USER_ID'])
        boot=db.execute('SELECT conv.stream_bootstrap(%s,%s)',(Jsonb(h.context),Jsonb(dict(client_request_id=uuid4().hex,title='Synthetic five views — test fixtures')))).fetchone()[0]
        h.context['conversation_id']=boot['conversation_id']
        h.left=h.source([('Synthetic A','2010','20'),('Synthetic A','2011','25'),('Synthetic A','2012','30')])
        one=h.source([('Synthetic A','2012','30')])
        rows=[dict(row_id=str(uuid4()),values=dict(subject='Synthetic opening',statement_role=role,quote=quote),cells={},evidence_ids=[])
              for role,quote in [('promise','Synthetic planned service.'),('outcome','Synthetic service began.')]]
        statements=h.store.save_result(h.context|{'idempotency_key':uuid4().hex},dict(kind='record_detail',normalised_args={},source_time_basis='captured',engine_version='synthetic/1',columns=[col('subject'),col('statement_role'),col('quote')],status='success',output=rows,row_count=2,coverage={},warnings=[],catalog_refs=[],render_tables={}),[])['handle']
        req=dict(conversation_id=boot['conversation_id'],report_id=boot['report_id'],client_request_id=uuid4().hex,message=dict(id=str(uuid4()),text='Load labelled synthetic views'),selection=[],answer_to=None)
        admission=db.execute("SELECT conv.stream_admit(%s,%s,clock_timestamp()+interval '45 seconds')",(Jsonb(h.context),Jsonb(req))).fetchone()[0]
        ctx=admission['context'];v=WidgetVersions(db);views={};hashes={}
        for preset in ('key_number','line','bar','table','source_comparison'):
            saved=create(v,h,preset,one if preset=='key_number' else statements if preset=='source_comparison' else h.left)
            if not saved['ok']:raise AssertionError(saved)
            full=WorkspaceTools(v).read(h.context,saved['spec']['id']);widget=stream_widget(full)
            views[preset]=dict(widget_id=widget['widget_id'],version=widget['version'],render_hash=full['presentation']['render_hash'])
            hashes[preset]={k:saved['version'][k] for k in ('spec_hash','data_hash','metadata_hash')}
            event=dict(seq=1,part_id=f"w:{widget['widget_id']}:1",type='data-widget',data=widget)
            db.execute('SELECT conv.stream_append(%s,%s,NULL)',(Jsonb(ctx),Jsonb(event)))
        from railway_engine.api.stream.http import terminal
        db.execute('SELECT conv.stream_finish(%s,%s)',(Jsonb(ctx),Jsonb(terminal(ctx['agent_run_id'],'completed','SYNTHETIC_FIXTURES'))))
        return boot|dict(widgets=views,original_hashes=hashes)


def container_seed():
    # Existing local-stack credentials are consumed in-process, never printed.
    from urllib.parse import urlsplit,urlunsplit
    p=urlsplit(os.environ['RAIL_API_DATABASE_URL'])
    url=urlunsplit(p._replace(netloc='rail_migrator:'+p.password+'@'+p.hostname+':'+str(p.port or 5432)))
    return seed(url)

if __name__=='__main__':print(json.dumps(container_seed()))


def prepare_scenarios():
    """Synthetic index/manual/resumed sequence for direct HTTP refusal checks."""
    from urllib.parse import urlsplit,urlunsplit
    from tests.engine.W.helpers import rescale
    p=urlsplit(os.environ['RAIL_API_DATABASE_URL'])
    url=urlunsplit(p._replace(netloc='rail_migrator:'+p.password+'@'+p.hostname+':'+str(p.port or 5432)))
    result=seed(url);wid=result['widgets']['line']['widget_id']
    with psycopg.connect(url,autocommit=True) as db,db.transaction():
        h=Harness(db);h.context.update(workspace_id=os.environ['RAIL_DEMO_WORKSPACE_ID'],user_id=os.environ['RAIL_DEMO_USER_ID'],conversation_id=result['conversation_id'])
        h.run=h.new_run(h.turn);v=WidgetVersions(db)
        assert v.call('step_rescale',rescale(wid),h.ctx(1))['ok']
        assert v.control(h.ctx(2,control=True),wid,kind='view',preset='table',base_period=None)['ok']
        assert v.call('step_rescale',rescale(wid,base_period='2011'),h.ctx(3))['ok']
    with psycopg.connect(url,autocommit=True) as db:
        from railway_engine.db.serving import ServingStore
        ServingStore(db).finish_run(h.context|dict(agent_run_id=h.run,task_id=h.turn,turn_id=h.turn),h.run,dict(status='completed',terminal_reason='SYNTHETIC_SCENARIO'))
    return result


def prepare_turn():
    """Three successful edits in one synthetic turn, ready for browser undo."""
    from urllib.parse import urlsplit,urlunsplit
    from tests.engine.W.helpers import rescale,annotation
    p=urlsplit(os.environ['RAIL_API_DATABASE_URL'])
    url=urlunsplit(p._replace(netloc='rail_migrator:'+p.password+'@'+p.hostname+':'+str(p.port or 5432)))
    result=seed(url);wid=result['widgets']['line']['widget_id']
    with psycopg.connect(url,autocommit=True) as db,db.transaction():
        h=Harness(db);h.context.update(workspace_id=os.environ['RAIL_DEMO_WORKSPACE_ID'],user_id=os.environ['RAIL_DEMO_USER_ID'],conversation_id=result['conversation_id'])
        h.run=h.new_run(h.turn);v=WidgetVersions(db)
        right=h.source([('Synthetic B','2010','40'),('Synthetic B','2011','60'),('Synthetic B','2012','80')],estimated=True)
        assert v.call('step_rescale',rescale(wid),h.ctx(1))['ok']
        assert v.call('step_append',dict(widget_id=wid,position='auto',show=True,handle=right),h.ctx(2))['ok']
        assert v.call('widget_annotate',annotation(wid,kind='status_callout',status='estimated'),h.ctx(3))['ok']
    with psycopg.connect(url,autocommit=True) as db:
        from railway_engine.db.serving import ServingStore
        ServingStore(db).finish_run(h.context|dict(agent_run_id=h.run,task_id=h.turn,turn_id=h.turn),h.run,dict(status='completed',terminal_reason='SYNTHETIC_SCENARIO'))
    return result


def evidence(report_ids):
    """Export public test evidence only; no connection settings or provider bodies."""
    from urllib.parse import urlsplit,urlunsplit
    p=urlsplit(os.environ['RAIL_API_DATABASE_URL'])
    url=urlunsplit(p._replace(netloc='rail_migrator:'+p.password+'@'+p.hostname+':'+str(p.port or 5432)))
    with psycopg.connect(url,autocommit=True) as db:
        conversations=[r[0] for r in db.execute('SELECT id FROM conv.conversation WHERE report_id=ANY(%s::uuid[])',(report_ids,))]
        versions=[r[0] for r in db.execute('SELECT to_jsonb(v) FROM serve.widget_version v JOIN serve.widget w ON w.id=v.widget_id WHERE w.origin_conversation_id=ANY(%s::uuid[]) ORDER BY v.widget_id,v.version',(conversations,))]
        results=[r[0] for r in db.execute('SELECT jsonb_build_object(\'handle\',handle,\'kind\',kind,\'input_manifest_digest\',input_manifest_digest,\'output_digest\',output_digest,\'render_tables\',render_tables) FROM serve.derived_result WHERE conversation_id=ANY(%s::uuid[])',(conversations,))]
        inputs=[r[0] for r in db.execute('SELECT to_jsonb(i) FROM serve.result_input i JOIN serve.derived_result d ON d.id=i.result_id WHERE d.conversation_id=ANY(%s::uuid[])',(conversations,))]
        calls=[r[0] for r in db.execute('SELECT jsonb_build_object(\'id\',m.id,\'provider\',provider,\'model_id\',model_id,\'status\',m.status,\'usage_known\',usage_known,\'input_tokens\',input_tokens,\'output_tokens\',output_tokens,\'agent_run_id\',m.agent_run_id) FROM ops.model_call m JOIN conv.agent_run r ON r.id=m.agent_run_id WHERE r.conversation_id=ANY(%s::uuid[])',(conversations,))]
        ledger=[r[0] for r in db.execute('SELECT jsonb_build_object(\'kind\',s.kind,\'amount_micro_usd\',amount_micro_usd,\'model_call_id\',model_call_id,\'agent_run_id\',s.agent_run_id) FROM ops.spend_entry s JOIN conv.agent_run r ON r.id=s.agent_run_id WHERE r.conversation_id=ANY(%s::uuid[])',(conversations,))]
        return dict(versions=versions,lineage=dict(results=results,inputs=inputs),model_calls=dict(provider_mode='scripted',calls=calls,ledger=ledger))


def publish(result):
    """Publish the prepared synthetic head through the ordinary stream journal."""
    from urllib.parse import urlsplit,urlunsplit
    from railway_engine.api.stream.http import terminal
    p=urlsplit(os.environ['RAIL_API_DATABASE_URL'])
    url=urlunsplit(p._replace(netloc='rail_migrator:'+p.password+'@'+p.hostname+':'+str(p.port or 5432)))
    with psycopg.connect(url,autocommit=True) as db,db.transaction():
        context=dict(workspace_id=os.environ['RAIL_DEMO_WORKSPACE_ID'],user_id=os.environ['RAIL_DEMO_USER_ID'])
        req={k:result[k] for k in ('conversation_id','report_id')}|dict(client_request_id=uuid4().hex,message=dict(id=str(uuid4()),text='Show prepared synthetic edit sequence'),selection=[],answer_to=None)
        ctx=db.execute("SELECT conv.stream_admit(%s,%s,clock_timestamp()+interval '45 seconds')",(Jsonb(context),Jsonb(req))).fetchone()[0]['context']
        full=WorkspaceTools(WidgetVersions(db)).read(ctx,result['widgets']['line']['widget_id']);widget=stream_widget(full)
        event=dict(seq=1,part_id=f"w:{widget['widget_id']}:{widget['version']}",type='data-widget',data=widget)
        db.execute('SELECT conv.stream_append(%s,%s,NULL)',(Jsonb(ctx),Jsonb(event)))
        db.execute('SELECT conv.stream_finish(%s,%s)',(Jsonb(ctx),Jsonb(terminal(ctx['agent_run_id'],'completed','SYNTHETIC_FIXTURES'))))
        return result
