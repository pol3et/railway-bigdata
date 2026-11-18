"""Atomic report snapshots and retry-safe feedback over existing serving writers."""
import base64
import json
from datetime import datetime
from uuid import UUID
from psycopg.errors import InsufficientPrivilege, SerializationFailure
from railway_engine.calculations.contracts import validator
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.presets import REGISTRY


def validate(kind, request, schema='report-workspace'):
    try:
        validator('schema/'+schema+'.schema.json#/$defs/'+kind).validate(request)
    except Exception as exc:
        raise ValueError('Invalid workspace request') from exc
    if 'base_version' in request and 'expected_head' in request and request['base_version'] != request['expected_head']:
        raise ValueError('Head aliases disagree')
    if kind in ('LayoutPut','LayoutExpectedHeadPut'):
        layout=request['layout']
        if len({x['item_id'] for x in layout}) != len(layout): raise ValueError('Duplicate item')
        for index,a in enumerate(layout):
            if a['col']+a['width']>12 or a['row']+a['height']>10000: raise ValueError('Layout bounds')
            for b in layout[:index]:
                if a['col']<b['col']+b['width'] and b['col']<a['col']+a['width'] and a['row']<b['row']+b['height'] and b['row']<a['row']+a['height']:
                    raise ValueError('Overlapping items')
    return request


def event(row):
    return {k:row[source] for k,source in [('feedback_id','id'),('run_id','agent_run_id')]} | {
        k:row[k] for k in ['conversation_id','message_id','workspace_id','user_id','polarity','reason_tags','text','target_kind','target_id','widget_versions_shown']
    } | {'created_at':row['created_at'].replace('+00:00','Z')}


def geometry(items):
    return [dict(item_id=i['widget_id'],widget_version=i['widget_version'],col=i['layout']['x'],row=i['layout']['y'],width=i['layout']['w'],height=i['layout']['h'],breakpoint='desktop') for i in items if i['kind']=='widget']


def read_workspace(db, scope, report_id):
    state=ServingStore(db)._call('serve.report_workspace',scope,report_id)
    return dict(report_version=state['report_version'],layout=geometry(state['items']),feedback=[event(f) for f in state['feedback']])


class ReportService:
    def __init__(self, store): self.store=store

    def _read(self, name, *args):
        with self.store.connection() as db, db.transaction():
            db.execute('SET LOCAL statement_timeout=3000')
            return ServingStore(db)._call(name,self.store.scope,*args)

    def list_reports(self, *, limit=50, status='active', cursor=None):
        if type(limit) is not int or not 1<=limit<=100 or status not in ('active','trashed'):
            raise ValueError('Invalid report list')
        position=None
        if cursor:
            try:
                if len(cursor)>512: raise ValueError('Cursor too long')
                position=json.loads(base64.b64decode(cursor,altchars=b'-_',validate=True))
                if not isinstance(position,dict) or set(position)!={'updated_at','report_id'}: raise ValueError('Invalid cursor')
                UUID(position['report_id']); timestamp=datetime.fromisoformat(position['updated_at'])
                if timestamp.tzinfo is None: raise ValueError('Missing timezone')
            except (ValueError,TypeError,KeyError) as exc:
                raise ValueError('Invalid report cursor') from exc
        result=self._read('serve.report_list',dict(limit=limit,status=status,cursor=position))
        more=len(result['items'])>limit
        result['items']=result['items'][:limit]
        last=result['items'][-1] if more else None
        result['next_cursor']=base64.urlsafe_b64encode(json.dumps({k:last[k] for k in ('updated_at','report_id')}).encode()).decode() if last else None
        return result

    def versions(self, report_id, limit=100):
        UUID(report_id)
        if type(limit) is not int or not 1<=limit<=100: raise ValueError('Invalid history limit')
        return self._read('serve.report_history',report_id,limit)

    @staticmethod
    def _board(state):
        from railway_engine.api.stream.projection import client_part
        from railway_engine.api.stream.labels import widget_labels
        result=dict(state['conversation'])
        result.update({k:state[k] for k in ('schema_version','conversation_id','title','report_version','undo_to','redo_to')})
        result.update(layout=geometry(state['items']),widgets=[widget_labels(w) for w in state['widgets']],feedback=[event(f) for f in state['feedback']])
        result['parts']=[dict(run_id=p['run_id'],seq=p['seq'],part=client_part(p['event']),display=p['display']) for p in result['parts']]
        return result

    def preview(self, report_id, version):
        UUID(report_id)
        if type(version) is not int or version<0: raise ValueError('Invalid version')
        with self.store.connection() as db, db.transaction():
            db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
            serving=ServingStore(db)
            state=serving._call('serve.report_snapshot',self.store.scope,report_id,version)
            return self._board(state)

    def _manage(self, report_id, request, operation, kind, schema, **extra):
        UUID(report_id); validate(kind,request,schema)
        with self.store.connection() as db, db.transaction():
            db.execute('SET LOCAL statement_timeout=3000')
            db.execute('SET LOCAL lock_timeout=3000')
            serving=ServingStore(db)
            result=serving._call('serve.report_manage',self.store.scope,report_id,request | extra | {'operation':operation})
            if operation in ('restore','remove'):
                return self._board(result)
            return result

    def rename(self, report_id, request):
        return self._manage(report_id,request,'rename','Rename','report-list')

    def trash(self, report_id, request):
        return self._manage(report_id,request,'trash','Mutation','report-list')

    def restore_from_trash(self, report_id, request):
        return self._manage(report_id,request,'restore_from_trash','Mutation','report-list')

    def restore(self, report_id, request):
        return self._manage(report_id,request,'restore','Restore','report-history')

    def remove_widget(self, report_id, widget_id, request):
        UUID(widget_id)
        return self._manage(report_id,request,'remove','Remove','report-history',widget_id=widget_id)

    def _mutate(self, report_id, request, operation, write):
        UUID(report_id)
        p=request | {'operation':operation}
        with self.store.connection() as db, db.transaction():
            db.execute('SET LOCAL statement_timeout=3000')
            db.execute('SET LOCAL lock_timeout=3000')
            serving=ServingStore(db)
            begun=serving._call('serve.report_action_begin',self.store.scope,report_id,p)
            if begun['replayed']: return begun['reply']
            scope=self.store.scope | {'conversation_id':begun['conversation_id']}
            state=serving._call('serve.report_workspace',scope,report_id)
            reply=write(serving,scope,state)
            return serving._call('serve.report_action_finish',scope,report_id,p,reply)

    def save_layout(self, report_id, request):
        validate('LayoutExpectedHeadPut' if isinstance(request,dict) and 'base_version' not in request and 'expected_head' in request else 'LayoutPut',request)
        def write(serving,scope,state):
            base=request.get('expected_head',request.get('base_version'))
            if base!=state['report_version']: raise SerializationFailure('Stale layout')
            old={i['widget_id']:i for i in state['items'] if i['kind']=='widget'}
            removed=set(old)-set(i['item_id'] for i in request['layout'])
            items=[{k:i[k] for k in ['item_key','kind','payload','layout','settings']} for i in state['items'] if i['kind']!='widget']
            for item in request['layout']:
                wid=item['item_id']
                if wid not in state['widget_ids'] and wid not in old: raise InsufficientPrivilege('Widget not in report')
                widget=serving.read_widget(scope,wid,item['widget_version'])
                preset=widget['spec'].get('view',{}).get('preset')
                minimum=REGISTRY[preset].min_size if preset in REGISTRY else (1,1)
                if item['width']<minimum[0] or item['height']<minimum[1]: raise ValueError('Below registry minimum')
                previous=old.get(wid,{})
                items.append(dict(item_key=previous.get('item_key',wid),kind='widget',widget_id=wid,widget_version=item['widget_version'],
                    payload=previous.get('payload',{}),settings=previous.get('settings',{}),layout=dict(x=item['col'],y=item['row'],w=item['width'],h=item['height'])))
            saved=serving.save_report_version(scope,report_id,base,dict(actor='user',origin='control',name=None,note='Removed widget' if removed else 'Rearranged',reason='remove' if removed else 'layout',links=[]),items)
            return dict(report_version=saved['version'],layout=request['layout'])
        return self._mutate(report_id,request,'layout',write)

    def feedback(self, request):
        validate('FeedbackPost',request)
        def write(serving,scope,state):
            run=next((r for r in state['messages'] if r['run_id']==request['run_id']),None)
            if run is None: raise InsufficientPrivilege('Run not in report')
            if run['message_id'] is None: raise SerializationFailure('Message not committed')
            for pin in request['widget_versions_shown']:
                if pin['widget_id'] not in state['widget_ids']: raise InsufficientPrivilege('Widget not in report')
                serving.read_widget(scope,pin['widget_id'],pin['version'])
            payload={k:request[k] for k in ['polarity','reason_tags','text','widget_versions_shown']}
            payload.update(message_id=run['message_id'],target_kind='message',target_id=run['message_id'])
            return event(serving.record_feedback(scope,payload))
        return self._mutate(request['report_id'],request,'feedback',write)
