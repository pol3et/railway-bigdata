"""Real database safeguards and independent arithmetic/status/lineage oracles."""
from concurrent.futures import ThreadPoolExecutor
import time

import psycopg
import pytest

from railway_engine.ask.compile import apply_patch, CompileError
from railway_engine.ask.execute import execute_pipeline
from railway_engine.calculations import CalculationError
from railway_engine.calculations.templates import PostgresTemplates
from tests.engine.AP.fixtures import Q2, ask, snapshot
from tests.engine.AP.safeguard_fixtures import compile_value, endpoint
from tests.engine.AP.test_forbidden_totals import total_ask, total_violation


def test_forbidden_total_repairs_execute_as_real_cited_results(connection):
    data,value=snapshot(),total_ask()
    for option in total_violation(value,data)['fix_options']:
        plan=compile_value(apply_patch(value,option['patch']),data,question=Q2)
        answer=execute_pipeline(plan,data,connection)
        assert answer['citations'] and answer['claims'] and answer['views']
        assert not any(s['op']=='aggregate' for s in plan.steps)


def test_partial_and_zero_change_keep_weakest_status_flags_and_lineage(connection):
    data,value=snapshot(),ask()
    endpoint(data,'AT','2010',value_status='provisional',flags=['p'],cell_flags=['break'])
    endpoint(data,'AT','2015',value_status='estimated_publisher',flags=['e'])
    plan=compile_value(value,data)
    result=execute_pipeline(plan,data,connection)
    row=next(r for r in result['steps'][0]['table'] if r['values']['geo']=='AT')
    assert row['cells']['percent_change']['value']=='5'
    assert row['cells']['percent_change']['value_status']=='estimated_publisher'
    assert {'break','derived'} <= set(row['cells']['percent_change']['cell_flags'])
    assert {'p','e'} <= set(row['cells']['percent_change']['flags'])
    assert len({r['record_id'] for r in result['steps'][0]['cell_lineage'][row['row_id']]['percent_change']})==2
    endpoint(data,'AT','2010',value_num='0')
    result=execute_pipeline(compile_value(value,data),data,connection)
    row=next(r for r in result['steps'][0]['table'] if r['values']['geo']=='AT')
    assert row['cells']['percent_change']['value'] is None
    assert row['cells']['percent_change']['missing_reason']=='undefined_calculation'


def test_cancelled_sql_returns_no_result_and_cleans_transaction(connection,database_url):
    before=connection.execute('SHOW statement_timeout').fetchone()[0]
    def operation():
        with PostgresTemplates(connection)._rows([]):
            connection.execute('SELECT pg_sleep(30)')
        return 'must not publish'
    with psycopg.connect(database_url,autocommit=True) as observer, ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(operation)
        deadline=time.monotonic()+3
        while time.monotonic()<deadline:
            wait=observer.execute('SELECT wait_event FROM pg_stat_activity WHERE pid=%s',
                                  (connection.info.backend_pid,)).fetchone()[0]
            if wait=='PgSleep': break
            time.sleep(0.01)
        else: pytest.fail('Calculation did not reach the cancellable SQL operation')
        connection.cancel_safe(timeout=3)
        # This SQL adapter maps PostgreSQL QueryCanceled to TIMEOUT; host turn
        # cancellation is owned by the runtime and is not reimplemented here.
        with pytest.raises(CalculationError) as exc: future.result(timeout=3)
        assert exc.value.code=='TIMEOUT'
    assert connection.execute('SHOW statement_timeout').fetchone()[0]==before
    assert connection.execute('SELECT count(*) FROM pg_class WHERE relnamespace=pg_my_temp_schema()').fetchone()[0]==0
    assert connection.execute('SELECT 1').fetchone()==(1,)


def test_restricted_database_role_cannot_widen_to_temporary_computation(database_url):
    with psycopg.connect(database_url,autocommit=True) as connection:
        connection.execute('SET ROLE rail_catalog_reader')
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            with PostgresTemplates(connection)._rows([]):
                pytest.fail('Read-only catalogue role obtained computation privileges')
        assert connection.execute('SELECT current_user').fetchone()[0]=='rail_catalog_reader'


def test_snapshot_provider_failure_never_publishes(connection):
    data=snapshot(); plan=compile_value(data=data)
    changed=snapshot(); changed['observations'][0]['value_num']='999'
    with pytest.raises(CompileError,match='SNAPSHOT_MISMATCH'):
        execute_pipeline(plan,changed,connection)
