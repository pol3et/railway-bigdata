"""CLI lifecycle host and offline event replay."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import signal
from uuid import uuid4

import psycopg
from railway_engine.calculations.contracts import validator
from .host import ask


def main(argv=None):
    parser=argparse.ArgumentParser(prog='runtime.loop')
    parser.add_argument('command',choices=['ask','replay','reconcile'])
    parser.add_argument('--workspace-id')
    parser.add_argument('--conversation-id')
    parser.add_argument('--report-id')
    parser.add_argument('--user-id',default=os.environ.get('RAIL_USER_ID'))
    parser.add_argument('--client-request-id',default=str(uuid4()))
    parser.add_argument('--question')
    parser.add_argument('--output',type=Path)
    parser.add_argument('--replay',type=Path)
    args=parser.parse_args(argv)
    if args.command=='reconcile':
        import time
        from railway_engine.api.stream.store import Store
        from railway_engine.models.bounded_io import BoundedIO
        if not args.workspace_id or not args.user_id: parser.error('workspace and user required')
        url=os.environ.get('RAIL_AGENT_DATABASE_URL',os.environ.get('RAIL_API_DATABASE_URL'))
        if not url: parser.error('RAIL_AGENT_DATABASE_URL required')
        store=Store(url,url,args.workspace_id,args.user_id)
        with BoundedIO('lifecycle',store.config(),deadline=time.monotonic()+45,cancel=None) as io:
            print(json.dumps({'reconciled':io.call('reconcile',{})}))
        return 0
    if args.replay:
        result=json.loads(args.replay.read_text())
        for event in result['events']: validator('schema/stream.schema.json').validate(event)
        result['replayed']=True
    else:
        for name in ('workspace_id','user_id','question'):
            if not getattr(args,name): parser.error('--'+name.replace('_','-')+' required')
        if bool(args.conversation_id) != bool(args.report_id):
            parser.error('--conversation-id and --report-id must be supplied together')
        if not os.environ.get('RAIL_API_DATABASE_URL'): parser.error('RAIL_API_DATABASE_URL required')
        async def execute():
            cancel=asyncio.Event()
            loop=asyncio.get_running_loop()
            for sig in (signal.SIGINT,signal.SIGTERM): loop.add_signal_handler(sig,cancel.set)
            context=dict(workspace_id=args.workspace_id,user_id=args.user_id,conversation_id=args.conversation_id,agent_run_id=None,
                task_id=None,turn_id=None,tool_call_id=None,idempotency_key=args.client_request_id,origin='chat',base_version=None,
                task=None,source_asof=None,system_asof=None,report_id=args.report_id)
            with psycopg.connect(os.environ['RAIL_API_DATABASE_URL'],autocommit=True,connect_timeout=3) as db:
                if db.execute('SELECT rolsuper FROM pg_roles WHERE rolname=current_user').fetchone()[0]:
                    raise RuntimeError('Runtime must use a provisioned non-superuser role')
                if context['conversation_id'] is None:
                    from .host import store_for
                    boot=await asyncio.to_thread(store_for(db,context).bootstrap,
                        dict(client_request_id='cli:'+args.client_request_id,title='Statistics analysis'))
                    context.update(boot)
                return await ask(db,context,args.question,args.client_request_id,cancel=cancel)
        try:
            result=asyncio.run(execute())
        except Exception as exc:
            print(json.dumps({'status':'failed','code':getattr(exc,'code','HOST_FAILURE')}))
            return 1
    serialized=json.dumps(result,indent=2)
    if args.output:
        args.output.parent.mkdir(parents=True,exist_ok=True)
        args.output.write_text(serialized+'\n')
    else: print(serialized)
    terminal=result['events'][-1]['data']
    print(json.dumps({'run_id':result['run_id'],'status':terminal['status'],'finish_reason':terminal['finish_reason'],
        'latency_ms':terminal['latency_ms'],'spend_micros':terminal['spend_micros'],'replayed':result['replayed']}))
    return 0 if terminal['status'] in ('completed','refused','partial','cancelled') else 1
