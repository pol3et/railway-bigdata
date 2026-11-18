"""Invalid model scope must be rejected before candidate SQL is dispatched."""
import asyncio
from copy import deepcopy

import psycopg
import pytest

from railway_engine.ask.compile import CompileError
from railway_engine.runtime.loop.ports import TurnFailure
from tests.engine.TE.conftest import db, ctx
from .test_statistics_ports import ports, request, QUESTION, policy_compile


class RecordingConnection:
    def __init__(self, connection):
        self.connection = connection
        self.statements = []

    def __getattr__(self, key):
        return getattr(self.connection, key)

    def execute(self, query, *args, **kwargs):
        self.statements.append(str(query))
        return self.connection.execute(query, *args, **kwargs)


@pytest.mark.parametrize('method', ['preview_statistics', 'compile_statistics'])
@pytest.mark.parametrize('catalogue_loaded', [False, True])
def test_invalid_candidate_types_and_period_domains_never_reach_sql(db, ctx, policy_compile, method, catalogue_loaded):
    policy, _ = policy_compile
    p = ports(db)
    if catalogue_loaded:
        asyncio.run(p.planning_context(ctx))
    recorder = RecordingConnection(db)
    p.evidence = recorder
    base = request()
    malformed = [None, base | {'references':None}, base | {'geos':[{'id':3, 'from':{'heard':'AT'}}]}]
    for bounds in ({'from':None, 'to':'2025'}, {'from':'2014'}, {},
                   {'from':'2014', 'to':'2010'}, {'from':'0000', 'to':'2014'},
                   {'from':2010, 'to':'2014'}, {'from':'2010', 'to':'2014', 'anchor':'latest'}):
        period = bounds | {'origin':{'heard':'2010-2014'}}
        malformed.append(base | {'period':period})
        scoped = deepcopy(base)
        scoped['measures'][0]['scope'] = {'period':period, 'frequency':deepcopy(base['frequency'])}
        malformed.append(scoped)
    malformed.append(base | {'frequency':{'value':'invalid', 'origin':{'default':'frequency.annual'}}})
    for candidate in malformed:
        with pytest.raises(CompileError, match='ASK_SCHEMA'):
            asyncio.run(getattr(p, method)(ctx, candidate, question=QUESTION, trusted_context={}, skill=policy))
        assert not recorder.statements, (candidate, recorder.statements)


def test_valid_candidate_connection_failure_remains_tool_unavailable(db, ctx, policy_compile, monkeypatch):
    from railway_engine.ask import runtime
    policy, _ = policy_compile
    p = ports(db)
    asyncio.run(p.planning_context(ctx))
    read_catalogue = runtime._read_catalogue
    def disconnected(connection, *args):
        # Lose only this test's connection at query dispatch, after the idle
        # connection guard. The driver then raises a real OperationalError.
        connection.close()
        return read_catalogue(connection, *args)
    monkeypatch.setattr(runtime, '_read_catalogue', disconnected)
    with psycopg.connect(db.info.dsn, autocommit=True) as broken:
        p.evidence = broken
        with pytest.raises(TurnFailure) as error:
            asyncio.run(p.preview_statistics(ctx, request(), question=QUESTION, trusted_context={}, skill=policy))
    assert error.value.code == 'TOOL_UNAVAILABLE'


@pytest.mark.parametrize('method', ['preview_statistics', 'compile_statistics'])
def test_direct_runtime_rejects_malformed_scope_before_transaction(db, ctx, policy_compile, method):
    from railway_engine.ask import runtime
    policy, _ = policy_compile
    p = ports(db)
    turn = asyncio.run(p.planning_context(ctx))
    recorder = RecordingConnection(db)
    value = request()
    value['period']['from'] = None
    with pytest.raises(CompileError, match='ASK_SCHEMA'):
        getattr(runtime, method)(recorder, ctx, turn, value, question=QUESTION,
                                 trusted_context={}, skill=policy, expires_at=p.expires_at)
    assert not recorder.statements
