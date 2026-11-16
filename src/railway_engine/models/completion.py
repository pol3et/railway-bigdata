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


def validate_receipt(value):
    decision_schema=json.loads(Path(__file__).with_name('completion.schema.json').read_text())
    schema=dict(type='object',additionalProperties=False,
        required=['provider','evidence_sha','reason','result'],properties=dict(
        provider=dict(type='string',minLength=1,maxLength=200),
        evidence_sha=dict(type='string',pattern='^[0-9a-f]{64}$'),
        reason=decision_schema['properties']['reason'],
        result=decision_schema['properties']['result']['oneOf'][0]))
    try:
        if len(json.dumps(value).encode())>65536:
            raise ValueError('Receipt too large')
        Draft202012Validator(schema).validate(value)
        if not value['result']['provider_request_id']:
            raise ValueError('Provider request identity required')
    except ValidationError as exc:
        raise ValueError('Invalid provider receipt') from exc
    return value


def execute(connection, operation, payload, deadline):
    from psycopg.types.json import Jsonb
    from .bounded_io import connect
    with connect(connection,deadline) as db:
        if operation=='pending':
            return db.execute("""SELECT coalesce(jsonb_agg(to_jsonb(v)),'[]')
                FROM admin.v_model_reconciliation v WHERE workspace_id=%s AND state<>'settled'""",
                (payload['workspace_id'],)).fetchone()[0]
        if operation=='receipt':
            receipt=validate_receipt(payload['receipt'])
            return db.execute('SELECT ops.intake_model_receipt(%s,%s,%s,%s,%s)',
                (payload['workspace_id'],payload['attempt_id'],payload['operator_id'],payload['request_id'],Jsonb(receipt))).fetchone()[0]
        decision=validate_decision(payload['decision'])
        return db.execute('SELECT ops.reconcile_model_call(%s,%s,%s,%s,%s)',
            (payload['workspace_id'],payload['attempt_id'],payload['operator_id'],payload['request_id'],Jsonb(decision))).fetchone()[0]


def add_commands(sub):
    for name in ('pending','reconcile','receipt'):
        command=sub.add_parser(name)
        command.add_argument('--workspace-id',type=UUID,required=True)
        if name!='pending':
            for ident in ('attempt-id','operator-id','request-id'):
                command.add_argument('--'+ident,type=UUID,required=True)
            command.add_argument('--'+('receipt' if name=='receipt' else 'decision'),type=Path,required=True)


def maintenance(args):
    from .bounded_io import BoundedIO
    name='RAIL_ADMIN_RO_DATABASE_URL' if args.command=='pending' else 'RAIL_ADMIN_OPS_DATABASE_URL'
    connection=os.environ.get(name)
    if not connection:
        raise ValueError(name+' required')
    payload=dict(workspace_id=str(args.workspace_id))
    if args.command!='pending':
        field='receipt' if args.command=='receipt' else 'decision'
        with getattr(args,field).open('rb') as source:
            data=source.read(65537)
        if len(data)>65536:
            raise ValueError('Decision too large')
        payload.update(attempt_id=str(args.attempt_id),operator_id=str(args.operator_id),
                       request_id=str(args.request_id))
        payload[field]=(validate_receipt if field=='receipt' else validate_decision)(json.loads(data))
    with BoundedIO('model',{'ledger':connection},deadline=time.monotonic()+45,cancel=None) as io:
        print(json.dumps(io.call(args.command,payload)))
    return 0
