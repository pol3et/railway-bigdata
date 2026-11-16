"""Resolve and freeze statistics under one short repeatable-read snapshot."""
from dataclasses import replace
from psycopg.pq import TransactionStatus

from railway_engine.calculations import CalculationError
from railway_engine.runtime.routing.statistics import resolve_request
from railway_engine.tools.evidence import snapshot
from railway_engine.tools.evidence.capture_refs import pack
from railway_engine.tools.evidence.scoped import routing_candidates, read_statistics
from .statistics_scope import RequestScope, bind_scope


def freeze_statistics(db, context, question: str, *, expires_at, cancel=None,
                      fallback=None, binding_id=None) -> tuple[str, RequestScope]:
    if db.info.transaction_status != TransactionStatus.IDLE:
        raise CalculationError('INVALID_ARGUMENT', 'Snapshot requires an idle connection.')
    if cancel is not None and cancel.is_set():
        raise TimeoutError('Snapshot cancelled')
    with db.transaction():
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        snapshot.guard(db, context, expires_at)
        candidates = routing_candidates(db, context, expires_at=expires_at, cancel=cancel)
        slots = resolve_request(question, candidates=candidates, **({'fallback': fallback} if fallback else {}))
        prepared = read_statistics(db, context, slots, expires_at=expires_at, cancel=cancel)
        scope = bind_scope(slots, manifest=prepared, manifest_handle='pending', binding_id=binding_id)
        manifest, rows = prepared['manifest'], prepared['observations']
        extra = dict(manifest=manifest, widget_selection={},
                     snapshot_data=pack([prepared['catalogue'], prepared['captures']]),
                     task_id=context['task_id'], evidence_manifest_sha='0' * 64)
        # Keep the shared storage/admission boundary and all its continuation rules.
        if cancel is not None and cancel.is_set():
            raise TimeoutError('Snapshot cancelled')
        snapshot.guard(db, context, expires_at)
        handle = snapshot._persist(db, context, manifest, rows, extra, expires_at, cancel)
        if cancel is not None and cancel.is_set():
            raise TimeoutError('Snapshot cancelled')
        snapshot.guard(db, context, expires_at)
    return handle, replace(scope, manifest_handle=handle)
