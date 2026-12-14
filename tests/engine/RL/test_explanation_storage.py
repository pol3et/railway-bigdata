"""Real frozen statistics, registered fixture documents, stream and inspector."""
import asyncio
from io import BytesIO
import json
import time
from uuid import uuid4

from railway_engine.api.stream.http import terminal
from railway_engine.api.stream.store import Store
from railway_engine.runtime.loop.service import Loop
from railway_engine.tools.evidence.service import EvidenceTools
from tests.engine.RL.support import LocalPorts
from tests.engine.RL.test_explain_saved import request, save_report
from tests.engine.RL.explanation_fixtures import SUPPORT


def publish_fixture(db, root, text=SUPPORT):
    from railway_engine.storage import Storage
    from tests.engine.EI.conftest import Inputs
    from tests.engine.EP.conftest import Document
    from tests.engine.EP.test_families import FixedEmbedder
    from railway_engine.documents.publication.indexing import GenerationIndexer
    root.mkdir(exist_ok=True)
    (root/'raw').mkdir(exist_ok=True)
    marker = root/'README.md'; marker.write_text('SYNTHETIC E2 fixture storage, not historical evidence.')
    store = Storage(root/'raw', db, mount_marker=marker)
    doc = Document(Inputs(db, store))
    first = doc.publish(text, pages=(1,))
    head = doc.advance({k:first[k] for k in ('passages','tables')})
    families = doc.manifest(head)['families']
    GenerationIndexer(db, store, embedder=FixedEmbedder()).index_generation(doc.id, families['passages'], families['tables'],
        dict(embedding_model=FixedEmbedder.model, model_revision=FixedEmbedder.revision, keyword_engine='builtin'))
    return doc


def publish_statistics(db, root, *, full_range=False):
    from railway_engine.storage import Storage
    from railway_engine.acquisition.stats import parse_bytes, publish_batch
    from railway_engine.acquisition.stats.parser import VERSION
    from railway_engine.documents.publication.lineage import register_capture_inputs
    root.mkdir(exist_ok=True)
    (root/'raw').mkdir(exist_ok=True)
    marker=root/'README.md'; marker.write_text('SYNTHETIC E2 statistics fixture; exact golden arithmetic values.')
    store=Storage(root/'raw',db,mount_marker=marker)
    data=('DATAFLOW,LAST UPDATE,freq,unit,geo,TIME_PERIOD,OBS_VALUE,OBS_FLAG,CONF_STATUS\n'
          'ESTAT:RAIL_GO_TOTAL(1.0),17/11/26,A,THS_T,AT,2008,121579,,\n'
          'ESTAT:RAIL_GO_TOTAL(1.0),17/11/26,A,THS_T,AT,2009,98887,,\n'
          + ('ESTAT:RAIL_GO_TOTAL(1.0),17/11/26,A,THS_T,AT,2007,120000,,\n'
             'ESTAT:RAIL_GO_TOTAL(1.0),17/11/26,A,THS_T,AT,2011,110000,,\n' if full_range else '')).encode()
    source=db.execute("SELECT id FROM raw.source WHERE source_key='eurostat-statistics'").fetchone()[0]
    artifact=store.put(BytesIO(data),dict(source_id=str(source),artifact_class='publisher_response',durability='original',
        retention_class='original',run_id=None,media_type='text/csv'))
    fetch=db.execute("INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha) VALUES (%s,%s,'https://example.invalid/e2-fixture','{}','manual','http','new_bytes',%s) RETURNING id",
        (source,str(uuid4()),artifact['sha256'])).fetchone()[0]
    pin=register_capture_inputs(db,store,source_id=source,sha=artifact['sha256'],processor_key='acq.stats_parse@1',processor_version=VERSION,
        settings={'dataset':'rail_go_total','fixture':'E2-synthetic'},code_path=__file__)
    publish_batch(db,parse_bytes(data,'rail_go_total'),source_id=source,fetch_id=fetch,input_manifest_sha=pin)


class HeldPorts(LocalPorts):
    explanation_model_enabled = True
    model_calls = 0
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        from .routing_support import routed_ports
        routed_ports(self,'explain-change')


    async def tool(self, name, args, ctx):
        if name == 'render_widget': return await LocalPorts.tool(self, name, args, ctx)
        tools = EvidenceTools(self.evidence, manifest_handle=self.manifest_handle, expires_at=self.expires_at)
        result = tools.call(name,args,ctx)
        return result, tools.metadata(ctx,result) if result['ok'] and name=='docs_read' else {}

    async def complete(self, messages, tools, ctx, step, **kwargs):
        self.model_calls += 1
        if kwargs.get('tool_choice') == 'stats_query':
            from tests.engine.BE.live_fixture import query_args
            args = query_args(['AT']) | dict(metric_id='rail.freight_tonnes',
                binding_id='eurostat.rail_go_total.ths_t',period_from='2008',period_to='2009')
            return dict(cost={'settled':0},tool_call=dict(name='stats_query',arguments=args,call_id='fixture-scope'))
        args = json.loads(messages[-1]['content'].split('data. ',1)[1])
        return dict(cost=dict(settled=0),tool_call=dict(name='final_answer',arguments=args,call_id='fixture-copy'))


def test_native_explanation_creates_one_normal_board_widget_and_replays(db, ctx, tmp_path):
    from railway_engine.tools.workspace.service import WorkspaceTools
    from railway_engine.widgets.versions import WidgetVersions
    from railway_engine.api.stream.explanation_display import resolve_explanation_display
    from tests.engine.RL.test_explain import pin
    publish_statistics(db, tmp_path/'stats', full_range=True)
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()), title='Explanation board fixture'))
    req = request(boot, 'Warum fiel Österreichs Gütermenge zwischen 2008 und 2009?')
    live = stream.admit(req)['context']
    async def execute(req, live):
        ports = HeldPorts(db, db, db, None, evidence_url='', workspace_url='', cancel=asyncio.Event(), deadline=time.monotonic()+45)
        events = [e async for e in Loop(ports).run(live['workspace_id'], live['conversation_id'], req,
                  context=live, cancel=ports.cancel, deadline=ports.deadline)]
        return ports, events
    ports, events = asyncio.run(execute(req, live))
    widgets = [e for e in events if e['type'] == 'data-widget']
    assert len(widgets) == 1, events
    widget = widgets[0]['data']
    assert widget['spec']['view']['preset'] == 'line'
    assert widget['placement']['mode'] == 'append'
    periods = {row['values']['period'] for row in widget['render_tables']['main']}
    assert min(periods) == '2007' and max(periods) == '2023'
    assert {'2008', '2009', '2011'} <= periods
    answer = next(e['data'] for e in events if e['type'] == 'data-answer')
    assert answer['widget_refs'] == [dict(widget_id=widget['widget_id'], version=widget['version'])]
    assert events[-1]['data']['widget_ids'] == [widget['widget_id']]
    display = resolve_explanation_display(answer, lambda h: ports.result(live, h), None, {}, None)
    sentence = ''.join(s['text'] for c in display['claims'] for s in c['segments'])
    assert "Austria's rail freight tonnes fell from 121,579 thousand tonnes in 2008 to 98,887 in 2009" in sentence
    assert '−18.7%' in sentence
    for event in events:
        if event['type'] != 'data-run': stream.append(live, event)
    stream.finish(live, events[-1])
    before = db.execute('SELECT count(*) FROM serve.widget_version').fetchone()[0]
    assert before == 1
    assert stream.admit(req)['replayed']
    for _ in range(2):
        replay = stream.call('stream_read', stream.scope, live['agent_run_id'], 0)
        assert len([e for e in replay['events'] if e['event']['type'] == 'data-widget']) == 1
    assert db.execute('SELECT count(*) FROM serve.widget_version').fetchone()[0] == before
    tools = WorkspaceTools(WidgetVersions(db))
    full = tools.read(live, widget['widget_id'])
    assert full['ok'] and full['spec']['sources'][0]['query_ref']['tool'] == 'stats_query'
    assert full['presentation']['cells']
    assert {'line', 'bar', 'table'} <= set(full['interaction']['allowed_presets'])
    # A selected series creates neither a duplicate tile nor a new version.
    selected = request(boot, 'Why did freight fall in 2009?', [pin(full, render_hash=full['presentation']['render_hash'])])
    selected_ctx = stream.admit(selected)['context']
    _, selected_events = asyncio.run(execute(selected, selected_ctx))
    assert not any(e['type'] == 'data-widget' for e in selected_events)
    assert db.execute('SELECT count(*) FROM serve.widget_version').fetchone()[0] == before


def test_real_e2_search_quote_persistence_and_reupload(db, ctx, tmp_path, monkeypatch):
    publish_statistics(db,tmp_path/'stats')
    doc=publish_fixture(db,tmp_path/'doc')
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Synthetic E2 report'))
    req=request(boot,'Why did freight in Austria fall in 2009?')
    live=stream.admit(req)['context']
    async def execute():
        p=HeldPorts(db,db,db,None,evidence_url='',workspace_url='',cancel=asyncio.Event(),deadline=time.monotonic()+45)
        return p,[e async for e in Loop(p).run(live['workspace_id'],live['conversation_id'],req,context=live,cancel=p.cancel,deadline=p.deadline)]
    p,events=asyncio.run(execute())
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    assert answer['coverage'][0]['state']=='covered',events
    assert len(answer['claims'])==5 and p.model_calls==1
    # A later reupload must not change the saved read/quote target.
    replacement=doc.publish('Unrelated later replacement',pages=(1,))
    current=db.execute('SELECT generation_manifest_sha FROM doc.document WHERE id=%s',(doc.id,)).fetchone()[0]
    doc.advance({'passages':replacement['passages']},current)
    monkeypatch.setenv('RAIL_EVIDENCE_DATABASE_URL',db.info.dsn)
    for e in events:
        if e['type']!='data-run': stream.append(live,e)
    stream.finish(live,terminal(live['agent_run_id'],'completed','fixture'))
    read=stream.call('stream_read',stream.scope,live['agent_run_id'],0)
    assert SUPPORT in json.dumps(read)
    assert 'Unrelated later replacement' not in json.dumps(read)
    assert 'publication date unknown; source event period 2009; requested change 2008→2009; attributed explanation' in json.dumps(read,ensure_ascii=False)
    assert db.execute('SELECT count(*) FROM ops.model_call WHERE agent_run_id=%s',(live['agent_run_id'],)).fetchone()[0]==0


def test_selected_statistics_pin_does_not_pick_up_new_publication(db, ctx, tmp_path):
    from tests.engine.RL.test_explain import pin
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot,full=asyncio.run(save_report(db,stream))  # Old manifest has no 2008/2009.
    publish_statistics(db,tmp_path/'new-stats')
    req=request(boot,'Why did freight fall in 2009?', [pin(full, render_hash=full['presentation']['render_hash'])])
    live=stream.admit(req)['context']
    async def execute():
        p=HeldPorts(db,db,db,None,evidence_url='',workspace_url='',cancel=asyncio.Event(),deadline=time.monotonic()+45)
        return [e async for e in Loop(p).run(live['workspace_id'],live['conversation_id'],req,context=live,cancel=p.cancel,deadline=p.deadline)]
    events=asyncio.run(execute())
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    assert not answer['claims'] and answer['coverage'][0]['state']=='not_observed',events
    assert 'No earlier period was substituted' in str(answer)


def test_public_text_explanation_requires_router_even_with_empty_document_corpus(db,ctx,tmp_path,monkeypatch):
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    from railway_engine.runtime.loop.ports import Ports
    from railway_engine.runtime.loop.service import run_turn
    publish_statistics(db,tmp_path/'stats')
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Empty corpus fixture'))
    req=request(boot,'Why did freight in Austria fall in 2009?')
    live=stream.admit(req)['context']
    role='e2_runtime_'+uuid4().hex
    db.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT').format(sql.Identifier(role)))
    db.execute(sql.SQL('GRANT rail_agent_writer,rail_result_reader,rail_result_writer,rail_catalog_reader,rail_stats_reader,rail_record_reader,rail_document_reader,rail_query_logger,rail_step_runner,rail_widget_writer,app_rw TO {} WITH INHERIT TRUE').format(sql.Identifier(role)))
    for name in ('RAIL_API_DATABASE_URL','RAIL_EVIDENCE_DATABASE_URL','RAIL_WORKSPACE_DATABASE_URL'):
        monkeypatch.setenv(name,make_conninfo(db.info.dsn,user=role))
    for name in ('RAIL_MODEL_SOURCE_ID','RAIL_RAW_ROOT','RAIL_HOSTED_ENV_FILE','RAIL_MODEL_PROFILE','RAIL_MODEL_QUALIFICATION'):
        monkeypatch.delenv(name,raising=False)
    # Replace only MCP transport; production entry, port setup, SQL permissions,
    # skill selection, evidence tools, calculation and answer remain real.
    monkeypatch.setattr(Ports,'tool',HeldPorts.tool)
    async def execute():
        return [e async for e in run_turn(live['workspace_id'],live['conversation_id'],req,context=live,
            cancel=asyncio.Event(),deadline=time.monotonic()+45)]
    try:
        events=asyncio.run(execute())
    finally:
        db.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(role)))
    answers=[e['data'] for e in events if e['type']=='data-answer']
    assert len(answers)==1
    assert answers[0]['limitation']['reason']=='service_unavailable'
    assert answers[0]['limitation']['code']=='CONFIGURATION_MISSING'
    assert answers[0]['claims']==[] and answers[0]['widget_refs']==[]
    assert events[-1]['data']['finish_reason']=='CONFIGURATION_MISSING',events
    assert 'analysis model is unavailable' in str(events)
    assert events[-1]['data']['spend_micros']==0
    assert db.execute('SELECT count(*) FROM ops.model_call WHERE agent_run_id=%s',(live['agent_run_id'],)).fetchone()[0]==0
