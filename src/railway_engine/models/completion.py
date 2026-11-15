"""Bounded operator inspection and audited decisions; never invokes a model."""
import json
import os
from pathlib import Path
import time
from uuid import UUID

from jsonschema import Draft202012Validator, ValidationError


def validate_decision(value):
    schema=json.loads(Path(__file__).with_name('completion.schema.json').read_text())
    try:
        if len(json.dumps(value).encode())>65536:
            raise ValueError('Decision too large')
        Draft202012Validator(schema).validate(value)
    except ValidationError as exc:
        raise ValueError('Invalid reconciliation decision') from exc
    return value


def execute(connection, operation, payload, deadline):
    from psycopg.types.json import Jsonb
    from .bounded_io import connect
    with connect(connection,deadline) as db:
        if operation=='pending':
            return db.execute("""SELECT coalesce(jsonb_agg(to_jsonb(v)),'[]')
                FROM admin.v_model_reconciliation v WHERE workspace_id=%s AND state<>'settled'""",
                (payload['workspace_id'],)).fetchone()[0]
        decision=validate_decision(payload['decision'])
        return db.execute('SELECT ops.reconcile_model_call(%s,%s,%s,%s,%s)',
            (payload['workspace_id'],payload['attempt_id'],payload['operator_id'],payload['request_id'],Jsonb(decision))).fetchone()[0]


def add_commands(sub):
    for name in ('pending','reconcile'):
        command=sub.add_parser(name)
        command.add_argument('--workspace-id',type=UUID,required=True)
        if name=='reconcile':
            for ident in ('attempt-id','operator-id','request-id'):
                command.add_argument('--'+ident,type=UUID,required=True)
            command.add_argument('--decision',type=Path,required=True)


def maintenance(args):
    from .bounded_io import BoundedIO
    name='RAIL_ADMIN_RO_DATABASE_URL' if args.command=='pending' else 'RAIL_ADMIN_OPS_DATABASE_URL'
    connection=os.environ.get(name)
    if not connection:
        raise ValueError(name+' required')
    payload=dict(workspace_id=str(args.workspace_id))
    if args.command=='reconcile':
        with args.decision.open('rb') as source:
            data=source.read(65537)
        if len(data)>65536:
            raise ValueError('Decision too large')
        payload.update(attempt_id=str(args.attempt_id),operator_id=str(args.operator_id),
                       request_id=str(args.request_id),decision=validate_decision(json.loads(data)))
    with BoundedIO('model',{'ledger':connection},deadline=time.monotonic()+45,cancel=None) as io:
        print(json.dumps(io.call(args.command,payload)))
    return 0
