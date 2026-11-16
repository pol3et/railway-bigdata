import psycopg
import pytest
from psycopg.types.json import Jsonb
from railway_engine.runtime.routing.statistics import resolve_request
from railway_engine.tools.evidence.scoped import routing_candidates, read_statistics
from tests.engine.SS.fixtures import QUESTION


@pytest.mark.parametrize('role', ['rail_stats_reader','rail_catalog_reader','rail_record_reader','rail_result_reader'])
def test_one_capability_does_not_grant_statistics_closure(db, ctx, role):
    slots = resolve_request(QUESTION, candidates=routing_candidates(db,ctx))
    db.execute('SET ROLE '+role)
    try:
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            read_statistics(db,ctx,slots)
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute('SELECT * FROM stats.observation')
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            db.execute("SELECT serve._statistics_catalogue(now(),NULL,true)")
    finally:
        db.execute('RESET ROLE')


def test_catalogue_reader_receives_only_routing_projection(db, ctx):
    db.execute('SET ROLE rail_catalog_reader')
    try:
        result = routing_candidates(db,ctx)
        assert set(result) == {'metrics','bindings','terms'}
        assert all(t['target_kind'] in ('metric','code') for t in result['terms'])
        assert all(set(m) == {'id','metric_key','label','status'} for m in result['metrics'])
    finally:
        db.execute('RESET ROLE')


def test_foreign_conversation_refuses(db, ctx):
    from uuid import uuid4
    slots=resolve_request(QUESTION,candidates=routing_candidates(db,ctx))
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        read_statistics(db,ctx | {'conversation_id':str(uuid4())},slots)
