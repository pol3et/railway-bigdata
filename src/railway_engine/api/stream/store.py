"""Short scoped transactions. Credentials never enter error responses or logs."""
from datetime import UTC, datetime, timedelta
import os
import time
from copy import deepcopy
import psycopg
from psycopg.types.json import Jsonb
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions.storage import read_complete
from .display import resolve_display
from .projection import client_part

def verify_role(db, roles):
    if db.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0]:
        raise ValueError('Superuser runtime connections are forbidden')
    for role in roles:
        if not db.execute("SELECT pg_has_role(current_user,%s,'USAGE')",(role,)).fetchone()[0]:
            raise ValueError('Runtime capability is not effective: '+role)


class Store:
    def __init__(self, api_url, agent_url, workspace_id, user_id):
        self.api_url,self.agent_url=api_url,agent_url
        self.scope=dict(workspace_id=workspace_id,user_id=user_id)

    def config(self):
        return dict(api_url=self.api_url, agent_url=self.agent_url, **self.scope)

    def connection(self, producer=False, *, deadline=None):
        from railway_engine.models.bounded_io import connect
        return connect(self.agent_url if producer else self.api_url,
                       deadline if deadline is not None else time.monotonic()+3)

    def workspace_connection(self, deadline=None):
        from railway_engine.models.bounded_io import connect
        return connect(os.environ.get('RAIL_WORKSPACE_DATABASE_URL',self.agent_url),
                       deadline if deadline is not None else time.monotonic()+3)

    def preflight(self):
        from railway_engine.skills.registry import default_registry
        default_registry()
        connections=[(self.api_url,['app_rw']),(self.agent_url,['rail_agent_writer']),
            (os.environ['RAIL_EVIDENCE_DATABASE_URL'],['rail_stats_reader','rail_result_writer','rail_step_runner']),
            (os.environ['RAIL_WORKSPACE_DATABASE_URL'],['rail_widget_writer','rail_result_reader','rail_step_runner'])]
        for url,roles in connections:
            with psycopg.connect(url,connect_timeout=3) as db: verify_role(db,roles)
        self.capabilities()  # Validate start-page promises against held evidence at startup.

    def call(self,name,*args,producer=False,deadline=None,cancel=None):
        # Function names are internal constants, never client input.
        with self.connection(producer,deadline=deadline) as db:
            with db.transaction():
                if name=='stream_snapshot': db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
                return db.execute('SELECT conv.'+name+'('+','.join(['%s']*len(args))+')',
                    tuple(Jsonb(a) if isinstance(a,(dict,list)) else a for a in args)).fetchone()[0]

    def capabilities(self):
        from railway_engine.catalogue import Catalogue
        from railway_engine.runtime.routing.capabilities import describe_measures
        from railway_engine.skills.registry import default_registry
        from .start_examples import checked_examples, read_inventory
        from railway_engine.models.bounded_io import connect
        with connect(os.environ['RAIL_EVIDENCE_DATABASE_URL'], time.monotonic()+3) as db:
            with db.transaction():
                db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY')
                snapshot = Catalogue.from_connection(db).snapshot
                inventory = read_inventory(db)
                return dict(measures=describe_measures(snapshot),
                            examples=checked_examples(snapshot, default_registry(), inventory))

    def bootstrap(self,payload): return self.call('stream_bootstrap',self.scope,payload)
    def admit(self,request,seconds=45,*,deadline=None,cancel=None):
        if request.get('action') is not None:
            from .ask_store import AskStore, Caller, check, error
            deadline=time.monotonic()+seconds if deadline is None else deadline
            caller=Caller(self.scope | {'conversation_id':request.get('conversation_id')},request.get('report_id'),deadline,cancel)
            try:
                check(caller)
                expires=datetime.now(UTC)+timedelta(seconds=min(45,deadline-time.monotonic()))
                with self.connection(True,deadline=deadline) as db:
                    return AskStore(db).admit(caller,request,expires)
            except Exception as exc: return error(exc).result()
        from railway_engine.models.ledger import remaining
        deadline = time.monotonic()+seconds if deadline is None else deadline
        expires = datetime.now(UTC)+timedelta(seconds=remaining(deadline,cancel))
        if request.get('selection'):
            from railway_engine.tools.workspace.service import WorkspaceTools
            from railway_engine.widgets.versions import WidgetVersions
            now=datetime.now(UTC).isoformat().replace('+00:00','Z')
            c=self.scope | dict(conversation_id=request['conversation_id'],agent_run_id=None,tool_call_id=None,task_id=None,turn_id=None,
                idempotency_key=request['client_request_id'],origin='chat',base_version=None,task=None,source_asof=now,system_asof=now)
            with self.workspace_connection(deadline) as db:
                for selection in request['selection']:
                    full=WorkspaceTools(WidgetVersions(db)).read(c,selection['widget_id'],selection['version'])
                    if not full.get('ok') or full['presentation']['render_hash']!=selection['render_hash']:
                        raise psycopg.errors.SerializationFailure('Selection is unavailable or stale')
                    rows={r['row_id'] for r in full['presentation']['render_tables']['main']}
                    if not set(selection['row_ids'])<=rows:
                        raise psycopg.errors.SerializationFailure('Selected rows are unavailable')
        from railway_engine.skills.continuations import typed_selection
        from railway_engine.skills.registry import default_registry
        from railway_engine.skills.run import SkillRun
        choice=typed_selection(request,registry=default_registry())
        # Only explicit continuations have an executor before the model runs.
        # Failed free-text setup must never fabricate a semantic route.
        with self.connection(True,deadline=deadline) as db, db.transaction():
            admission=db.execute('SELECT conv.stream_admit(%s,%s,%s)',
                (Jsonb(self.scope),Jsonb(request),expires)).fetchone()[0]
            if not admission['replayed'] and choice is not None:
                db.execute('SELECT conv.record_skill_selection(%s,%s)',
                    (Jsonb(admission['context']),Jsonb(SkillRun(choice).record())))
            return admission
    def read(self,run,after=0,*,deadline=None,cancel=None): return self.call('stream_read',self.scope,run,after,deadline=deadline)
    def snapshot(self,report):
        from railway_engine.api.evidence.reports import read_workspace
        from .labels import widget_labels
        with self.connection() as db, db.transaction():
            db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            result=db.execute('SELECT conv.stream_snapshot(%s,%s)',(Jsonb(self.scope),report)).fetchone()[0]
            result.update(read_workspace(db,self.scope,report))
            serving=ServingStore(db)
            state=serving._call('serve.report_state',self.scope,report)
            result['title']=state['title']
            result['widgets']=[widget_labels(w) for w in serving._call('serve.report_widgets',self.scope,report)]
            result['run_details']={run:serving._call('conv.stream_details',self.scope,run)
                for run in dict.fromkeys(p['run_id'] for p in result['parts'])}
        result['parts']=[dict(run_id=p['run_id'],seq=p['seq'],part=client_part(p['event']),display=p['display']) for p in result['parts']]
        return result
    def action_context(self,conversation_id):
        now=datetime.now(UTC).isoformat().replace('+00:00','Z')
        return self.scope | dict(conversation_id=conversation_id,agent_run_id=None,tool_call_id=None,task_id=None,turn_id=None,
            idempotency_key='read-widget',origin='control',base_version=None,task=None,source_asof=now,system_asof=now)
    def widget_action(self,widget_id,request,undo=False):
        from .widget_actions import WidgetActions
        with psycopg.connect(os.environ['RAIL_WORKSPACE_DATABASE_URL'],autocommit=True,connect_timeout=3,
                options='-c statement_timeout=3000 -c lock_timeout=3000') as db:
            return WidgetActions(db).mutate(self.scope,widget_id,request,undo=undo)
    def widget_read(self,widget_id,conversation_id,report_id,version=None):
        from .widget_actions import WidgetActions
        with psycopg.connect(os.environ['RAIL_WORKSPACE_DATABASE_URL'],autocommit=True,connect_timeout=3,
                options='-c statement_timeout=3000 -c lock_timeout=3000') as db:
            return WidgetActions(db).read(self.action_context(conversation_id),widget_id,report_id,version)
    def heartbeat(self,c,token,*,deadline=None,cancel=None):
        try:
            return self.call('stream_heartbeat',c,token,producer=True,deadline=deadline)
        except (psycopg.errors.QueryCanceled,psycopg.errors.LockNotAvailable):
            # Terminal operations may briefly lock the producer control row.
            # Report that bounded check as inconclusive without killing the
            # I/O session. The host still honors the original lease and deadline.
            return None
    def append(self,c,event,*,deadline=None,cancel=None):
        client_part(event)  # Reject invalid canonical/client envelopes before persistence.
        display=None
        if event['type']=='data-answer':
            with self.connection(deadline=deadline) as db:
                def resolve(handle):
                    result=read_complete(ServingStore(db),c,handle)
                    if result['agent_run_id']!=c['agent_run_id']: raise ValueError('Wrong run')
                    return result
                if event['data'].get('answer_type')=='passage' and event['data']['claims']:
                    from .display import resolve_document_display
                    from railway_engine.tools.evidence.quotes import resolve_quote
                    reads=self.call('stream_document_reads',self.scope,c['agent_run_id'],deadline=deadline)
                    async def quote(pid,lo,hi,*,read_handles):
                        first=resolve(read_handles[0])
                        with psycopg.connect(os.environ['RAIL_EVIDENCE_DATABASE_URL'],autocommit=True,connect_timeout=3) as evidence:
                            return resolve_quote(evidence,c,first['render_tables']['manifest_handle'],pid,lo,hi,read_handles=read_handles)
                    if all(claim['id'].startswith(('e2-value:', 'e2-quote:', 'e2-support:')) for claim in event['data']['claims']):
                        from .explanation_display import resolve_explanation_display
                        def attribution(handle, pid):
                            result = resolve(handle)
                            with psycopg.connect(os.environ['RAIL_EVIDENCE_DATABASE_URL'],autocommit=True,connect_timeout=3) as evidence:
                                return evidence.execute('SELECT agent_v.document_attribution(%s,%s,%s)',
                                    (Jsonb(c), result['evidence_manifest_sha'], pid)).fetchone()[0]
                        display=resolve_explanation_display(event['data'],resolve,quote,reads,attribution)
                    else:
                        from railway_engine.tools.evidence.snapshot import load
                        first=resolve(next(iter(reads)))
                        frozen=load(db,c,first['render_tables']['manifest_handle'])
                        if frozen['evidence_manifest_sha'] != first['evidence_manifest_sha']:
                            raise ValueError('Document read differs from its frozen manifest')
                        display=resolve_document_display(event['data'],quote,reads,
                            document_selection=frozen.get('document_selection'))
                else:
                    display=resolve_display(event['data'],resolve)
        return self.call('stream_append',c,event,display,producer=True,deadline=deadline)
    def finish(self,c,event,*,deadline=None,cancel=None):
        client_part(event)
        return self.finalize(c['agent_run_id'],event,deadline=deadline)
    def finalize(self,run,event=None,*,cancel=False,reconcile=False,deadline=None):
        from railway_engine.tools.workspace.service import WorkspaceTools
        from railway_engine.widgets.versions import WidgetVersions
        from railway_engine.runtime.lifecycle import terminal
        with self.connection(True,deadline=deadline) as db, db.transaction():
            def sql(name,*args):
                return db.execute('SELECT conv.'+name+'('+','.join(['%s']*len(args))+')',tuple(Jsonb(a) if isinstance(a,dict) else a for a in args)).fetchone()[0]
            state=sql('stream_recovery',self.scope,run)
            c=state['context']
            if reconcile and (not state['active'] or not state['expired']): return
            for ref in state['widgets'] if state['active'] else []:
                with self.workspace_connection(deadline) as workspace:
                    if ServingStore(workspace)._call('serve.approval_unpublished', c, ref['widget_id']):
                        continue
                    full=WorkspaceTools(WidgetVersions(workspace)).read(c,ref['widget_id'],ref['version'])
                packet=full['presentation'];spec=deepcopy(full['spec']);spec['view']=packet['view']
                recovered=dict(seq=1,part_id=f"w:{ref['widget_id']}:{ref['version']}",type='data-widget',data=dict(**ref,slot_id=None,state='ready',spec=spec,
                    render_tables=packet['render_tables'],cells=packet['cells'],layout_hints=dict(min_cols=4,min_rows=3,pref_cols=8,pref_rows=5,aspect=None,compact_preset=None,compact_below_cols=None),
                    placement=dict(mode='append',anchor_widget_id=None),diagnostics=full['execution']['diagnostics']))
                client_part(recovered);sql('stream_recover_append',c,recovered)
            if cancel: return sql('stream_cancel',c,run)
            journal=sql('stream_read',c,run,0)
            widgets=[p['event']['data']['widget_id'] for p in journal['events'] if p['event']['type']=='data-widget']
            event=deepcopy(event) if event is not None else terminal(run,'failed','HOST_INTERRUPTED')
            if widgets:
                event['data']['widget_ids']=list(dict.fromkeys(widgets))
                if event['data']['status']=='failed': event['data']['status']='partial'
            return sql('stream_finish',c,event)
    def cancel(self,run): return self.finalize(run,cancel=True)
    def reconcile(self,*,deadline=None,cancel=None):
        runs=self.call('stream_candidates',self.scope,producer=True,deadline=deadline)
        for run in runs: self.finalize(run,reconcile=True,deadline=deadline)
        return runs
    def inspect(self,run,evidence):
        from pathlib import Path
        from railway_engine.storage import Storage
        try:
            result=self.call('stream_inspect',self.scope,run,evidence)
        except psycopg.errors.InsufficientPrivilege:
            return self.call('stream_document_inspect',self.scope,run,evidence) | {'guards':self.details(run)['guards']}
        result['guards']=self.details(run)['guards']
        journal=self.read(run)['events']
        from railway_engine.api.evidence.statistics import source_target
        for capture in result['captures']:
            capture['source_target']=source_target(run,capture)
            key=capture['selector'].get('key',{})
            scope={name:key.get(name) for name in ('geo','unit')}
            if capture['source_target'] and any(value is None for value in scope.values()):
                from railway_engine.acquisition.stats.binding import profile_from_manifest
                resolved=self.call('stream_source_target',self.scope,run,evidence,
                    capture['edition_id'],capture['reading_id'],capture['fetch_id'])
                binding=resolved.get('statistics_binding')
                if binding:
                    profile=profile_from_manifest(binding['manifest'],dataset=binding['dataset']).config
                    dimensions={d['name']:d.get('constant',key.get(d.get('column')))
                                for d in profile['dimensions']}
                    value=next((v for v in profile['values'] if v['column']==capture['selector'].get('column')),None)
                    if value:
                        dimensions.update(value['dimensions'])
                        for name in scope:
                            if scope[name] is None: scope[name]=dimensions.get(name)
            capture['observation'].update(scope)
            capture['artifact_available']=None
            if os.environ.get('RAIL_RAW_ROOT'):
                capture['artifact_available']=(Path(os.environ['RAIL_RAW_ROOT'])/Storage.key(capture['artifact_sha'])).is_file()
            for entry in journal:
                if entry['event']['type']!='data-widget': continue
                widget=entry['event']['data']
                if any(evidence in row['evidence_ids'] for row in widget['render_tables']['main']):
                    for source in widget['spec']['sources']:
                        query=source.get('query_ref',{})
                        if query.get('tool')=='stats_query': capture['observation']['metric']=query['arguments']['metric_id']
        return result
    def document_lineage(self,target):
        from railway_engine.api.evidence.documents import validate_target
        validate_target(target)
        result=self.call('stream_document_target',self.scope,target)
        return dict(target=target,manifest_handle=result['manifest_handle'],window=result['window'],
            evidence_id=target['evidence_id'],original_sha=result['resolution']['artifact_sha'],
            page_images=[a['sha256'] for a in result['artifacts'] if a['media_type']=='image/png'])
    def details(self,run):
        return self.call('stream_details',self.scope,run)

    def display(self,run):
        events=self.read(run)['events']
        return next((e['display'] for e in reversed(events) if e['display'] is not None),{'claims':[]})

    def fetch_request(self,payload):
        from railway_engine.api.evidence.fetch_store import FetchStore
        return FetchStore(self).request(payload)

    def fetch_status(self,request_id,conversation_id):
        from railway_engine.api.evidence.fetch_store import FetchStore
        return FetchStore(self).status(request_id,conversation_id)

    def fetch_by_offer(self,offer_id,conversation_id):
        from railway_engine.api.evidence.fetch_store import FetchStore
        return FetchStore(self).by_offer(offer_id,conversation_id)
    def web_read(self,payload):
        return self.call('web_search_read',self.scope,payload)

    def web_keep(self,payload):
        with self.connection() as db:
            return db.execute('SELECT acq.web_keep(%s,%s)',(Jsonb(self.scope),Jsonb(payload))).fetchone()[0]
