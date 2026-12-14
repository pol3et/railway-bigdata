"""Only model replies are scripted; runtime, snapshots and edits use real storage."""
import asyncio
from copy import deepcopy
from datetime import UTC, datetime
import time
from railway_engine.api.stream.store import Store
from railway_engine.runtime.loop.ports import Ports, TurnFailure
from railway_engine.runtime.loop.service import Loop
from railway_engine.tools.workspace.service import WorkspaceTools
from railway_engine.tools.evidence.service import EvidenceTools
from railway_engine.widgets.versions import WidgetVersions
from tests.engine.BE.live_fixture import request, query_args
from tests.engine.W.helpers import rescale, annotation

FINAL = dict(status='completed',reason=None,answer_type='widget_change',claims=[],verdicts=[],coverage=[],widget_refs=[],limitations=[],question=None,next_actions=[])

class Script:
    def __init__(self, calls):
        self.calls=list(calls); self.count=0; self.handle=None
    def complete(self,*args,**kwargs):
        item=self.calls[self.count] if self.count<len(self.calls) else ('final_answer',FINAL)
        self.count+=1
        if isinstance(item,Exception): raise item
        name,arguments=item
        arguments=deepcopy(arguments)
        if arguments.get('handle')=='$append': arguments['handle']=self.handle
        return dict(cost={'settled':0},tool_call=dict(call_id=str(self.count),name=name,arguments=arguments))

def exercise(db, seed, text, selection, calls, *, answer_to=None, hook=None, finalize=True, journal=True):
    store=Store(db.info.dsn,db.info.dsn,seed['workspace_id'],seed['user_id'])
    message=request(seed,text,selection=selection,answer_to=answer_to)
    admission=store.admit(message)
    ctx=admission['context']
    async def go():
        model=Script(calls); signal=asyncio.Event()
        deadline=time.monotonic()+max(0,(datetime.fromisoformat(admission['deadline_at'])-datetime.now(UTC)).total_seconds())
        ports=Ports(db,db,db,model,evidence_url='',workspace_url='',cancel=signal,deadline=deadline)
        if text in ('Undo', 'Undo turn'):
            from tests.engine.RL.routing_support import routed_ports
            routed_ports(ports,'widget-undo')
        if message['selection'] and not message['answer_to'] and not text.lower().startswith('undo'):
            from tests.engine.RL.planner_support import SelectedModel
            ports.gateway=SelectedModel(model,db,ctx)
        dispatched=[]
        async def direct(name,args,context):
            dispatched.append((name,args))
            service=(WorkspaceTools(WidgetVersions(db),expires_at=ports.expires_at,manifest_handle=ports.manifest_handle)
                if name in ('step_rescale','step_append','widget_annotate','widget_reconfigure') else
                EvidenceTools(db,expires_at=ports.expires_at,manifest_handle=ports.manifest_handle))
            result=await asyncio.to_thread(service.call,name,args,context)
            if name=='stats_query' and result['ok']: model.handle=result['handle']
            if hook: hook(name,result,ports,context)
            return result,{}
        ports.tool=direct
        # Exercise the host's real lease maintenance while the model/tool port
        # works. Buffering everything without a heartbeat invents producer loss
        # on slower machines even when the unchanged task deadline still holds.
        from railway_engine.runtime.lifecycle import heartbeat_loop
        class DirectIO:
            def call(self, operation, payload):
                return getattr(store, operation)(**payload)
        age=max(0,(datetime.now(UTC)-datetime.fromisoformat(admission['heartbeat_at'])).total_seconds())
        beat=asyncio.create_task(heartbeat_loop(DirectIO(),ctx,admission['lease_token'],signal,last_alive=time.monotonic()-age))
        events=[]
        try:
            async for event in Loop(ports).run(ctx['workspace_id'],ctx['conversation_id'],message,context=ctx,cancel=signal,deadline=ports.deadline):
                events.append(event)
                if journal and event['type']!='data-run':
                    await asyncio.to_thread(store.append,ctx,event)
        except Exception as exc:
            exc.add_note('Runtime events before journal failure: ' + repr(events))
            raise
        finally:
            beat.cancel()
            await asyncio.gather(beat,return_exceptions=True)
        if finalize: store.finish(ctx,events[-1])
        return dict(events=events,ctx=ctx,ports=ports,dispatched=dispatched,model=model,store=store,admission=admission)
    return asyncio.run(go())

def head(db,ctx,wid):
    return WorkspaceTools(WidgetVersions(db)).read(ctx,wid)

def answer(result):
    return next(e['data'] for e in result['events'] if e['type']=='data-answer')

def terminal(result):
    return result['events'][-1]['data']

def selection(full):
    from tests.engine.ES.test_request import SELECTION
    return [SELECTION[0] | dict(widget_id=full['spec']['id'],version=full['spec']['version'],render_hash=full['presentation']['render_hash'])]

# Unlike W's arbitrary-note fixture, chat admission accepts only derived text.
from tests.engine.W.helpers import annotation as _annotation

def annotation(wid, **kw):
    return _annotation(wid, **(dict(text=None) | kw))

def publish_synthetic(db, root, *, suppressed=False, provisional=False):
    """Explicit synthetic publisher revision, including two valid base years."""
    from datetime import UTC, datetime
    from io import BytesIO
    from uuid import uuid4
    from railway_engine.acquisition.stats import parse_bytes, publish_batch
    from railway_engine.storage import Storage
    root.mkdir(parents=True,exist_ok=True)
    marker=root/'README.md'; marker.write_text('SYNTHETIC ES publisher fixture, not research evidence.\n')
    (root/'raw').mkdir(exist_ok=True)
    storage=Storage(root/'raw',db,mount_marker=marker)
    rows=['DATAFLOW,LAST UPDATE,freq,unit,geo,TIME_PERIOD,OBS_VALUE,OBS_FLAG,CONF_STATUS']
    stamp=datetime.now(UTC).isoformat()
    for g,n in [('HU',100),('AT',200),('EU27_2020',300)]:
        for y in range(2010,2015):
            value=str(n+(y-2010)*10); flag='p' if provisional else ('e' if y==2012 else '')
            confidential=''
            if suppressed and g=='EU27_2020' and y==2010: value='';confidential='C';flag=''
            rows.append(f'ESTAT:RAIL_PA_TOTAL(1.0),{stamp},A,MIO_PKM,{g},{y},{value},{flag},{confidential}')
    data=('\n'.join(rows)+'\n').encode()
    source=db.execute("SELECT id FROM raw.source WHERE source_key='eurostat-statistics'").fetchone()[0]
    artifact=storage.put(BytesIO(data),dict(source_id=str(source),artifact_class='publisher_response',durability='original',retention_class='original',run_id=None,media_type='text/csv'))
    fetch=db.execute("INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,artifact_sha) VALUES (%s,%s,'https://example.test/es-synthetic','{}','manual','http','new_bytes',%s) RETURNING id",(source,str(uuid4()),artifact['sha256'])).fetchone()[0]
    from railway_engine.documents.publication.lineage import register_capture_inputs
    from railway_engine.acquisition.stats.parser import VERSION
    batch=parse_bytes(data,'rail_pa_total')
    pin=register_capture_inputs(db,storage,source_id=source,sha=artifact['sha256'],
        processor_key='acq.stats_parse@1',processor_version=VERSION,code_path=__file__,
        settings=dict(fixture='ES synthetic publisher',dataset=batch.dataset,config_digest=batch.config_digest))
    publish_batch(db,batch,source_id=source,fetch_id=fetch,input_manifest_sha=pin)


def accept_proposal(db, result):
    """Explicit test person: decide only after the producer has paused/finished."""
    from railway_engine.approvals import apply_accepted
    from railway_engine.db.serving import ServingStore
    ctx = result['ctx']
    row = db.execute("SELECT id,preview FROM serve.approval WHERE workspace_id=%s AND request->'context'->>'agent_run_id'=%s AND status='pending'", (ctx['workspace_id'],ctx['agent_run_id'])).fetchone()
    assert row, result['events']
    ServingStore(db)._call('serve.approval_decide',ctx,str(row[0]),'accepted',row[1]['sha256'])
    applied = apply_accepted(db,ctx,str(row[0]))
    assert applied['ok'],applied
    return applied
