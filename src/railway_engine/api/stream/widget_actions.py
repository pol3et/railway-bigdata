"""Authenticated direct operations; receipts and versions commit atomically."""
from copy import deepcopy
from datetime import UTC, datetime
import psycopg
from psycopg.types.json import Jsonb
from railway_engine.calculations import CalculationError
from railway_engine.calculations.contracts import validator
from railway_engine.widgets.versions import WidgetVersions
from railway_engine.tools.workspace.service import WorkspaceTools
from .labels import widget_labels


def stream_widget(full):
    packet=full['presentation']; spec=deepcopy(full['spec']); spec['view']=packet['view']
    widget=dict(widget_id=spec['id'],version=spec['version'],slot_id=None,
                state='ready' if full['execution']['table'] else 'empty',spec=spec,
                render_tables=packet['render_tables'],cells=packet['cells'],layout_hints=packet['layout_hints'],
                placement=dict(mode='replace',anchor_widget_id=None),diagnostics=full['execution']['diagnostics'])
    validator('schema/stream.schema.json#/$defs/Widget').validate(widget)
    return widget_labels(widget)


def failure(code,message,interaction=None):
    return dict(ok=False,error=CalculationError(code,message).as_dict(),interaction=interaction)


class WidgetActions:
    def __init__(self,connection):
        self.db=connection; self.versions=WidgetVersions(connection); self.tools=WorkspaceTools(self.versions)

    def sql(self,name,*args):
        return self.db.execute('SELECT serve.'+name+'('+','.join(['%s']*len(args))+')',
            tuple(Jsonb(a) if isinstance(a,dict) else a for a in args)).fetchone()[0]

    def reply(self,full):
        if not full['ok']: return dict(ok=False,error=full,interaction=None)
        reply=dict(ok=True,widget=stream_widget(full),interaction=full['interaction'])
        validator('schema/widget-interaction.schema.json#/$defs/Reply').validate(reply)
        return reply

    def read(self,context,widget_id,report_id,version=None):
        with self.db.transaction():
            self.sql('widget_actions',context,report_id)  # verifies report/actor/conversation scope
            return self.reply(self.tools.read(context,widget_id,version))

    def mutate(self,scope,widget_id,request,*,undo=False):
        try:
            validator('schema/widget-interaction.schema.json#/$defs/'+('UndoRequest' if undo else 'EditRequest')).validate(request)
            now=datetime.now(UTC).isoformat().replace('+00:00','Z')
            context={k:scope[k] for k in ('workspace_id','user_id')}
            context.update(conversation_id=request['conversation_id'],idempotency_key=request['client_request_id'],
                origin='undo' if undo else 'control',base_version=request['base_version'],agent_run_id=None,
                task_id=None,turn_id=None,tool_call_id=None,task=None,source_asof=now,system_asof=now)
            with self.db.transaction():
                # Receipt insertion takes a widget FK key-share lock. Serialize
                # before that insert so two actions cannot deadlock on upgrade.
                self.versions._lock(context,'widget:'+widget_id)
                receipt=self.sql('widget_action_begin',context,request|dict(widget_id=widget_id,action='undo' if undo else 'edit'))
                if receipt['reply'] is not None:
                    reply=deepcopy(receipt['reply'])
                    if reply.get('widget'): reply['widget']=widget_labels(reply['widget'])
                    return reply
                context=receipt['context']
                full=self.tools.read(context,widget_id)
                if not full['ok']: result=self.reply(full)
                elif full['spec']['version']!=request['base_version'] or full['presentation']['render_hash']!=request['render_hash']:
                    result=failure('STALE_VERSION','The widget changed; reload its current version.',full['interaction'])
                else:
                    changed=(self.tools.undo(context,widget_id,request['scope']) if undo else
                        self.tools.control(context,widget_id,**{k:request[k] for k in ('kind','preset','base_period')}))
                    result=self.reply(changed)
                    if not result['ok']: result['interaction']=full['interaction']
                validator('schema/widget-interaction.schema.json#/$defs/Reply').validate(result)
                return self.sql('widget_action_finish',context,request['client_request_id'],result)
        except psycopg.errors.InsufficientPrivilege:
            return failure('SCOPE_MISMATCH','Widget or report scope refused.')
        except psycopg.errors.SerializationFailure:
            return failure('STALE_VERSION','Request identity was already used for a different action.')
