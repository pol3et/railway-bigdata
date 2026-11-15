"""Short scoped transactions. Credentials never enter error responses or logs."""
from datetime import UTC, datetime, timedelta
import os
from copy import deepcopy
import psycopg
from psycopg.types.json import Jsonb
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions.storage import read_complete
from .display import resolve_display
from .projection import client_part

class Store:
    def __init__(self, api_url, agent_url, workspace_id, user_id):
        self.api_url,self.agent_url=api_url,agent_url
        self.scope=dict(workspace_id=workspace_id,user_id=user_id)

    def connection(self, producer=False):
        return psycopg.connect(self.agent_url if producer else self.api_url,autocommit=True,
            connect_timeout=3,options='-c statement_timeout=3000 -c lock_timeout=3000')

    def call(self,name,*args,producer=False):
        # Function names are internal constants, never client input.
        with self.connection(producer) as db:
            with db.transaction():
                db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ' if name=='stream_snapshot' else 'SET LOCAL statement_timeout=3000')
                return db.execute('SELECT conv.'+name+'('+','.join(['%s']*len(args))+')',
                    tuple(Jsonb(a) if isinstance(a,(dict,list)) else a for a in args)).fetchone()[0]

    def bootstrap(self,payload): return self.call('stream_bootstrap',self.scope,payload)
    def admit(self,request,seconds=45):
        return self.call('stream_admit',self.scope,request,datetime.now(UTC)+timedelta(seconds=seconds),producer=True)
    def read(self,run,after=0): return self.call('stream_read',self.scope,run,after)
    def snapshot(self,report):
        result=self.call('stream_snapshot',self.scope,report)
        result['parts']=[dict(run_id=p['run_id'],seq=p['seq'],part=client_part(p['event']),display=p['display']) for p in result['parts']]
        return result
    def heartbeat(self,c,token): return self.call('stream_heartbeat',c,token,producer=True)
    def append(self,c,event):
        client_part(event)  # Reject invalid canonical/client envelopes before persistence.
        display=None
        if event['type']=='data-answer':
            with self.connection() as db:
                def resolve(handle):
                    result=read_complete(ServingStore(db),c,handle)
                    if result['agent_run_id']!=c['agent_run_id']: raise ValueError('Wrong run')
                    return result
                display=resolve_display(event['data'],resolve)
        return self.call('stream_append',c,event,display,producer=True)
    def finish(self,c,event):
        client_part(event)
        return self.finalize(c['agent_run_id'],event)
    def finalize(self,run,event=None,*,cancel=False,reconcile=False):
        from railway_engine.tools.workspace.service import WorkspaceTools
        from railway_engine.widgets.versions import WidgetVersions
        from .http import terminal
        with self.connection(True) as db, db.transaction():
            def sql(name,*args):
                return db.execute('SELECT conv.'+name+'('+','.join(['%s']*len(args))+')',tuple(Jsonb(a) if isinstance(a,dict) else a for a in args)).fetchone()[0]
            state=sql('stream_recovery',self.scope,run)
            c=state['context']
            if reconcile and (not state['active'] or not state['expired']): return
            for ref in state['widgets'] if state['active'] else []:
                with psycopg.connect(os.environ.get('RAIL_WORKSPACE_DATABASE_URL',self.agent_url),autocommit=True,connect_timeout=3) as workspace:
                    full=WorkspaceTools(WidgetVersions(workspace)).read(c,ref['widget_id'],ref['version'])
                packet=full['presentation'];spec=deepcopy(full['spec']);spec['view']=packet['view']
                recovered=dict(seq=1,part_id=f"w:{ref['widget_id']}:{ref['version']}",type='data-widget',data=dict(**ref,slot_id=None,state='ready',spec=spec,
                    render_tables=packet['render_tables'],cells=packet['cells'],layout_hints=dict(min_cols=4,min_rows=3,pref_cols=8,pref_rows=5,aspect=None,compact_preset=None,compact_below_cols=None),
                    placement=dict(mode='append',anchor_widget_id=None),diagnostics=full['execution']['diagnostics']))
                client_part(recovered);sql('stream_recover_append',c,recovered)
            if cancel: return sql('stream_cancel',c,run)
            if event is None:
                journal=sql('stream_read',c,run,0)
                widgets=[p['event']['data']['widget_id'] for p in journal['events'] if p['event']['type']=='data-widget']
                event=terminal(run,'partial' if widgets else 'failed','HOST_INTERRUPTED');event['data']['widget_ids']=widgets
            return sql('stream_finish',c,event)
    def cancel(self,run): return self.finalize(run,cancel=True)
    def reconcile(self):
        for run in self.call('stream_candidates',self.scope,producer=True): self.finalize(run,reconcile=True)
    def inspect(self,run,evidence): return self.call('stream_inspect',self.scope,run,evidence)
    def display(self,run):
        events=self.read(run)['events']
        return next((e['display'] for e in reversed(events) if e['display'] is not None),{'claims':[]})
