import asyncio
from copy import deepcopy
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from threading import Event
import time
from types import SimpleNamespace
from uuid import uuid4

import pytest
from psycopg.pq import TransactionStatus

from railway_engine.ask.compile import CompileError
from railway_engine.runtime.loop.ports import Ports, TurnFailure
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions.storage import load_source, read_complete
from tests.engine.TE.conftest import db, ctx
from .fixtures import ask


def ports(db, **kwargs):
    return Ports(db, db, db, None, evidence_url='', workspace_url='', cancel=Event(),
                 deadline=time.monotonic()+120, **kwargs)


def request():
    value = ask(2)
    value.update(geos=[{'id':'AT', 'from':{'heard':'AT'}}], geo_set=None, highlight=[])
    value['period'] = {'from':'2010', 'to':'2014', 'origin':{'heard':'2010-2014'}}
    value['steps'] = [{'op':'change.pct','from':'2010','to':'2014','by':'geo'}]
    value['outputs'] = [{'show':'series'}, {'show':'step','step':0}]
    return value


QUESTION = 'rail passenger kilometres AT 2010-2014'


def test_named_publisher_keeps_bounded_held_alternatives_for_gap_offers(db, ctx, policy_compile):
    policy, _ = policy_compile
    p = ports(db)
    turn = asyncio.run(p.planning_context(ctx))
    primary = next(b for b in turn.catalogue['bindings'] if b['binding_key']=='eurostat.rail_pa_total.ths_pas')
    value = request()
    value.update(steps=[], outputs=[{'show':'series'}],
        geos=[{'id':'HU','from':{'context':'checked'}}],
        publisher={'id':primary['publisher_id'],'from':{'context':'checked'}},
        period={'from':'2010','to':'2020','origin':{'context':'checked'}})
    value['measures']=[{'metric':'rail.passengers','from':{'context':'checked'}}]
    frozen = asyncio.run(p.preview_statistics(ctx,value,question='',
        trusted_context={'checked':['HU','rail.passengers',primary['publisher_id'],'2010/2020']},skill=policy))
    from railway_engine.catalogue.lookup import CatalogueLookup
    candidates = CatalogueLookup(frozen.snapshot).alternative_coverage('rail.passengers','HU','2015','2020','A',
        exclude_binding=primary['binding_key'])
    assert len(candidates)==1 and all(c['observed'] for c in candidates[0]['cells'])
    assert frozen.pipeline.sources[0]['binding_id']==primary['binding_key']


@pytest.fixture
def policy_compile(monkeypatch):
    """Spy on the real policy compiler, without substituting its validation."""
    from railway_engine.ask import runtime
    from railway_engine.ask.compile import compile_ask
    from railway_engine.rules.types import EXECUTABLE_OPERATIONS, SkillPolicy
    policy = SkillPolicy('statistics', '1.0', EXECUTABLE_OPERATIONS, ('plan',), 'a'*64)
    seen = []
    def compile_with_policy(*args, skill, **kwargs):
        assert skill is policy
        seen.append(skill)
        return compile_ask(*args, skill=skill, **kwargs)
    monkeypatch.setattr(runtime, 'compile_ask', compile_with_policy)
    return policy, seen


def test_compile_execute_reopen_idempotent_native_and_derived(db, ctx, policy_compile):
    policy, seen = policy_compile
    p = ports(db)
    turn = asyncio.run(p.planning_context(ctx))
    assert turn.source_asof == ctx['source_asof']
    assert turn.catalogue['observations'] == []
    search = asyncio.run(p.catalogue_lookup(ctx, 'catalogue_search', {'lookups':[{'text':'AT','kind':'geo'}]}))
    assert search['results'][0]['candidates'][0]['id'] == 'AT'
    coverage = asyncio.run(p.catalogue_lookup(ctx, 'catalogue_coverage',
        dict(metric='rail.passenger_km', geos=['AT'], geo_set=None, period_from='2010', period_to='2014', frequency='A')))
    assert coverage['cells_observed'] == 5
    frozen = asyncio.run(p.compile_statistics(ctx, request(), question=QUESTION, trusted_context={}, skill=policy))
    assert seen == [policy]
    assert frozen.pipeline.skill_sha256 == policy.sha256
    assert db.info.transaction_status == TransactionStatus.IDLE
    result = asyncio.run(p.execute_statistics(ctx, frozen))
    again = asyncio.run(p.execute_statistics(ctx, frozen))
    assert result.sources[0]['handle'] == again.sources[0]['handle']
    assert result.steps[0]['handle'] == again.steps[0]['handle']
    store = ServingStore(db)
    native = read_complete(store, ctx, result.sources[0]['handle'])
    derived = read_complete(store, ctx, result.steps[0]['handle'])
    assert native['kind'] == 'stats_query' and derived['kind'] == 'analysis'
    required = {'source_metadata','binding','query_ref','captures','citations','manifest_handle','evidence_manifest_sha','task_id'}
    assert required <= native['render_tables'].keys()
    assert native['render_tables']['query_ref']['tool'] == 'stats_query'
    assert native['render_tables']['binding']['geos'] == ['AT']
    resolved = load_source(store, ctx, result.steps[0]['handle'], 's1')
    assert resolved.source.value_field == 'percent_change'
    assert resolved.citations
    assert asyncio.run(p.saved_query(ctx, dict(handle=result.sources[0]['handle'], query_ref=native['render_tables']['query_ref'])))['binding']
    assert result.citations and result.answer['claims']
    assert p.manifest_handle == frozen.manifest_handle


def test_cancel_after_registration_rolls_back(db, ctx, policy_compile, monkeypatch):
    from railway_engine.tools.evidence import snapshot
    policy, _ = policy_compile
    p = ports(db)
    original = snapshot._persist
    def cancel_after(*args, **kwargs):
        handle = original(*args, **kwargs)
        p.cancel.set()
        return handle
    monkeypatch.setattr(snapshot, '_persist', cancel_after)
    with pytest.raises(TurnFailure, match='cancel'):
        asyncio.run(p.compile_statistics(ctx, request(), question=QUESTION, trusted_context={}, skill=policy))
    assert db.info.transaction_status == TransactionStatus.IDLE
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0] == 0
    assert db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0] == 0


def test_frozen_identity_and_foreign_context_fail_closed(db, ctx, policy_compile):
    policy, _ = policy_compile
    p = ports(db)
    frozen = asyncio.run(p.compile_statistics(ctx, request(), question=QUESTION, trusted_context={}, skill=policy))
    bad = deepcopy(frozen.snapshot)
    bad['observations'][0]['value_num'] = '999999'
    with pytest.raises(CompileError, match='SNAPSHOT_MISMATCH'):
        asyncio.run(p.execute_statistics(ctx, replace(frozen, snapshot=bad)))
    with pytest.raises(CompileError, match='PIPELINE_MISMATCH'):
        asyncio.run(p.execute_statistics(ctx, replace(frozen, pipeline=replace(frozen.pipeline, understood_as='changed'))))
    with pytest.raises(TurnFailure):
        asyncio.run(p.execute_statistics(ctx | {'conversation_id':str(uuid4())}, frozen))


def test_phase_role_and_forced_choice_forwarded():
    calls = []
    class Gateway:
        planning_qualified = True
        settings = SimpleNamespace(role=lambda role: {'priority':'interactive'})
        def complete(self, *args, **kwargs):
            calls.append((args, kwargs))
            return {'ok':True}
    p = ports(None)
    p.gateway = Gateway()
    p.skill_run = SimpleNamespace(limits={'model_calls':6,'role':'analyst','output_tokens':2048},
        tools=('submit_plan','ask_user'), prompt_version='test',
        skill=SimpleNamespace(manifest={'schema_version':'skill/2',
            'phase_roles':{'route':'router','plan':'analyst','repair':'repair','final':'final'}}))
    p.skill_run.phase_role = lambda phase: p.skill_run.skill.manifest['phase_roles'][phase]
    for phase in ('plan','repair','final'):
        asyncio.run(p.complete([], [{'name':'submit_plan'},{'name':'ask_user'}], {'agent_run_id':'run'}, 1,
                               phase=phase, tool_choice='required'))
        assert calls[-1][0][0] == p.skill_run.skill.manifest['phase_roles'][phase]
        assert calls[-1][1]['tool_choice'] == 'required'


def test_observation_sink_called_once():
    from railway_engine.runtime.loop.observation import ObservationBuilder
    records = []
    p = ports(None, observation_sink=records.append)
    p.guard_receipts = [dict(name='isolation_prefix', outcome='applied')]
    record = ObservationBuilder('run', SimpleNamespace(elapsed_ms=0, models=[], tools=[]), heard=[]).finish('cancelled')
    p.observe(record)
    p.observe(record)
    assert records == [record | {'checks': [dict(id='guard:isolation_prefix', passed=True,
        reason='applied', evidence_refs=[])]}]
    assert record['checks'] == []


def test_cancellation_joins_manifest_load_before_connection_close(monkeypatch):
    from railway_engine.ask import runtime
    from railway_engine.runtime.loop import ports as ports_module
    p = ports(None)
    reached, release, finished = Event(), Event(), Event()
    async def planning(ctx):
        return None
    def load(*args):
        reached.set()
        try:
            assert release.wait(3)
            return {}
        finally:
            finished.set()
    p.planning_context = planning
    monkeypatch.setattr(runtime, 'compile_statistics', lambda *a, **k: SimpleNamespace(manifest_handle='handle'))
    monkeypatch.setattr(ports_module, 'load', load)
    async def exercise():
        pending = asyncio.create_task(p.compile_statistics({}, request(), question=QUESTION, trusted_context={}, skill=None))
        assert await asyncio.to_thread(reached.wait, 3)
        pending.cancel()
        try:
            await asyncio.sleep(0.01)
            assert not pending.done(), 'The connection owner must wait for the active load worker.'
            pending.cancel()
            await asyncio.sleep(0.01)
            assert not pending.done(), 'Repeated cancellation must still wait for the worker.'
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await pending
        assert finished.is_set()
    asyncio.run(exercise())


def test_async_cancellation_waits_for_transaction_rollback(db, ctx, policy_compile, monkeypatch):
    from railway_engine.tools.evidence import snapshot
    policy, _ = policy_compile
    p = ports(db)
    reached, release = Event(), Event()
    original = snapshot._persist
    def hold_after_registration(*args, **kwargs):
        result = original(*args, **kwargs)
        reached.set()
        assert release.wait(3)
        return result
    monkeypatch.setattr(snapshot, '_persist', hold_after_registration)
    async def exercise():
        pending = asyncio.create_task(p.compile_statistics(ctx, request(), question=QUESTION, trusted_context={}, skill=policy))
        assert await asyncio.to_thread(reached.wait, 3)
        pending.cancel()
        await asyncio.sleep(0)
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await pending
    asyncio.run(exercise())
    assert p.cancel.is_set()
    assert db.info.transaction_status == TransactionStatus.IDLE
    assert db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0] == 0


def test_cancel_during_result_save_rolls_back_all_outputs(db, ctx, policy_compile, monkeypatch):
    policy, _ = policy_compile
    p = ports(db)
    frozen = asyncio.run(p.compile_statistics(ctx, request(), question=QUESTION, trusted_context={}, skill=policy))
    before = db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0]
    original = ServingStore.save_result
    def cancelled(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        p.cancel.set()
        return result
    monkeypatch.setattr(ServingStore, 'save_result', cancelled)
    with pytest.raises(TurnFailure):
        asyncio.run(p.execute_statistics(ctx, frozen))
    assert db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0] == before


@pytest.mark.parametrize('unknown', ['publisher', 'geo_set'])
def test_unheld_id_gets_compiler_violation_not_database_error(db, ctx, policy_compile, unknown):
    policy, _ = policy_compile
    value = request() | {unknown:{'id':'not-held', 'from':{'heard':'unheld entity'}}}
    if unknown == 'geo_set': value['geos'] = []
    with pytest.raises(CompileError, match='P-ID-1'):
        asyncio.run(ports(db).compile_statistics(ctx, value, question=QUESTION+' unheld entity',
                                               trusted_context={}, skill=policy))


def test_index_compiles_only_after_exact_values_are_available(db, ctx, policy_compile):
    policy, _ = policy_compile
    value = request() | {'steps':[{'op':'rescale.index_base','base_period':'2010'}]}
    p = ports(db)
    frozen = asyncio.run(p.compile_statistics(ctx, value, question=QUESTION, trusted_context={}, skill=policy))
    result = asyncio.run(p.execute_statistics(ctx, frozen))
    assert result.steps[0]['table'][0]['values']['indexed'] == '100'


def test_restricted_runtime_role_can_compile_and_reopen(db, ctx, policy_compile):
    import psycopg
    from psycopg import sql
    from psycopg.conninfo import make_conninfo
    policy, _ = policy_compile
    role = 'ports_'+uuid4().hex
    db.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT').format(sql.Identifier(role)))
    db.execute(sql.SQL('GRANT rail_agent_writer,rail_result_reader,rail_result_writer,rail_catalog_reader,rail_stats_reader,rail_record_reader,rail_step_runner,app_rw TO {} WITH INHERIT TRUE').format(sql.Identifier(role)))
    try:
        with psycopg.connect(make_conninfo(db.info.dsn, user=role), autocommit=True) as reader:
            p = ports(reader)
            frozen = asyncio.run(p.compile_statistics(ctx, request(), question=QUESTION, trusted_context={}, skill=policy))
            result = asyncio.run(p.execute_statistics(ctx, frozen))
            assert read_complete(ServingStore(reader), ctx, result.sources[0]['handle'])['kind'] == 'stats_query'
    finally:
        db.execute(sql.SQL('DROP ROLE {}').format(sql.Identifier(role)))


def test_registration_lock_timeout_rolls_back(db, ctx, policy_compile):
    import psycopg
    policy, _ = policy_compile
    with psycopg.connect(db.info.dsn, autocommit=True) as blocker, blocker.transaction():
        blocker.execute("SELECT pg_advisory_xact_lock(hashtextextended('manifest:'||%s||%s||%s,0))",
                        (ctx['workspace_id'], ctx['conversation_id'], ctx['task_id']))
        p = ports(db)
        p.deadline = time.monotonic()+0.2
        p.expires_at = (datetime.now(UTC)+timedelta(seconds=0.2)).isoformat()
        with pytest.raises(TurnFailure) as stopped:
            asyncio.run(p.compile_statistics(ctx, request(), question=QUESTION, trusted_context={}, skill=policy))
        assert stopped.value.code == 'TIMEOUT'
    assert db.info.transaction_status == TransactionStatus.IDLE
    assert db.execute('SELECT count(*) FROM serve.evidence_manifest').fetchone()[0] == 0
    assert db.execute('SELECT count(*) FROM serve.derived_result').fetchone()[0] == 0
