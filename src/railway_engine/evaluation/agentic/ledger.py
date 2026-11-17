"""Authoritative, fresh-statement receipts and observation reconciliation."""
from psycopg.types.json import Jsonb


def read_receipts(db, context):
    # A dedicated autocommit connection avoids an old snapshot hiding settlement.
    if not db.autocommit:raise ValueError('receipt reader requires autocommit')
    return db.execute('SELECT eval.agentic_receipts(%s)',(Jsonb(context),)).fetchone()[0]


def reconcile(snapshot, model_calls=None):
    rows=snapshot['attempts']
    ids=[r['attempt_id'] for r in rows]
    if len(ids)!=len(set(ids)):raise ValueError('duplicate ledger attempt')
    for row in rows:
        for key in ('settled_micro_usd','latency_ms'):
            if row[key] is not None and (type(row[key]) is not int or row[key]<0):
                raise ValueError('invalid ledger '+key)
    complete=snapshot['complete'] and all(r['settled_micro_usd'] is not None and
        r['latency_ms'] is not None and r.get('usage_known',True) for r in rows)
    if model_calls is not None:
        dispatched=[c['attempt_id'] for c in model_calls if c['dispatched']]
        if len(dispatched)!=len(set(dispatched)):raise ValueError('duplicate observation attempt')
        complete=complete and None not in dispatched and set(dispatched)==set(ids)
    return rows,bool(complete)
