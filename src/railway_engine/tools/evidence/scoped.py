"""Trusted statistics selectors; no global corpus or project discovery."""
from psycopg.types.json import Jsonb

from railway_engine.statistics.types import StatisticsReadSpec
from .snapshot import guard


def _check(db, context, expires_at, cancel):
    if cancel is not None and cancel.is_set():
        raise TimeoutError('Snapshot cancelled')
    if expires_at is not None:
        guard(db, context, expires_at)


def routing_candidates(db, context, *, expires_at=None, cancel=None):
    _check(db, context, expires_at, cancel)
    return db.execute('SELECT agent_v.statistics_routing_candidates(%s)',
                      (context['system_asof'],)).fetchone()[0]


def read_statistics(db, context, slots: StatisticsReadSpec, *, expires_at=None, cancel=None):
    _check(db, context, expires_at, cancel)
    selector = {key: getattr(slots, key) for key in
                ('metric_id', 'geos', 'period_from', 'period_to', 'frequency', 'publisher_id')}
    result = db.execute('SELECT agent_v.statistics_snapshot_candidates(%s,%s)',
                        (Jsonb(context), Jsonb(selector))).fetchone()[0]
    _check(db, context, expires_at, cancel)
    return result
