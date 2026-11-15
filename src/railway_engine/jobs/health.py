"""Read-only bounded readiness. Liveness is separate from model qualification."""
import json
import os
from pathlib import Path
from queue import Queue, Empty
import threading
import time

import psycopg
from psycopg.rows import dict_row

STAMP = Path('/tmp/rail-jobs-health.json')


def write_stamp(component, queues, path=STAMP):
    path = Path(path)
    value = dict(version=1, pid=os.getpid(), updated_at=time.time(), component=component, queues=list(queues))
    temporary = path.with_suffix('.partial')
    temporary.write_text(json.dumps(value))
    temporary.replace(path)


def _probe(jobs, path):
    from .bootstrap import manifests
    value = json.loads(Path(path).read_text())
    if value['version'] != 1 or value['component'] not in ('worker', 'reaper'):
        raise ValueError('stamp')
    age = time.time() - value['updated_at']
    if not 0 <= age < 75 or type(value['pid']) is not int or value['pid'] <= 0:
        raise ValueError('stale')
    os.kill(value['pid'], 0)
    expected = manifests()
    with psycopg.connect(jobs.dsn, autocommit=True, connect_timeout=2,
                         options='-c statement_timeout=1000 -c lock_timeout=500', row_factory=dict_row) as db:
        stored = {p['processor_key']: p for p in db.execute('SELECT * FROM ops.processor')}
    for item in expected:
        row = stored.get(item['processor_key'])
        if not row or any(row[key] != item[key] for key in ('handler', 'queue_key', 'idempotency_template', 'payload_schema', 'result_schema')):
            raise ValueError('registry_configuration')
    if value['component'] == 'worker':
        from railway_engine.storage import Storage
        from .components import DSNS, validate_connection
        owners = {m['owner_role'] for m in expected if m['queue_key'] in value['queues'] and m['cost_class'] != 'model'}
        if owners:
            Storage(os.environ['RAIL_RAW_ROOT'], None)
            if any(not os.environ.get(DSNS[owner]) for owner in owners):
                raise ValueError('missing_worker_port')
            for owner in owners:
                with psycopg.connect(os.environ[DSNS[owner]], autocommit=True, connect_timeout=2,
                                     options='-c statement_timeout=1000 -c lock_timeout=500') as worker_db:
                    validate_connection(worker_db, owner)
    registered_queues = {p['queue_key'] for p in expected}
    absent = sorted(set(value['queues']) - registered_queues)
    return dict(component=value['component'], status='ready', queues=value['queues'], heartbeat_age_s=round(age, 3),
                capabilities={'paid_execution': 'held_unqualified', 'unregistered_queues': absent,
                              'protected_execution': 'deferred', 'prelabel': 'deferred'})


def check(jobs, path=STAMP):
    results = Queue(maxsize=1)
    def probe():
        try:
            results.put(_probe(jobs, path))
        except Exception:
            results.put(dict(component='jobs', status='unhealthy', error='readiness_failed'))
    threading.Thread(target=probe, daemon=True).start()
    try:
        return results.get(timeout=2.8)
    except Empty:
        return dict(component='jobs', status='unhealthy', error='readiness_deadline')
