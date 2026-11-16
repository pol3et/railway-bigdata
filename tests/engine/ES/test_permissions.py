import concurrent.futures
from uuid import uuid4
import psycopg
from tests.engine.ES.fixtures import *


def test_real_reader_and_foreign_workspace_cannot_write(db,selected):
    seed,sel=selected;wid=sel['widget_id'];count=db.execute('SELECT count(*) FROM serve.widget_version').fetchone()[0]
    ctx=seed|dict(base_version=1)
    db.execute('SET ROLE rail_result_reader')
    try:
        result=WidgetVersions(db).call('step_rescale',rescale(wid),ctx)
        assert not result['ok']
    finally: db.execute('RESET ROLE')
    result=WidgetVersions(db).call('step_rescale',rescale(wid),ctx|dict(workspace_id=str(uuid4())))
    assert not result['ok']
    assert db.execute('SELECT count(*) FROM serve.widget_version').fetchone()[0]==count


def test_concurrent_control_has_one_winner(db,selected):
    seed,sel=selected;wid=sel['widget_id']
    def change(preset):
        with psycopg.connect(db.info.dsn,autocommit=True) as connection:
            ctx=seed|dict(origin='control',agent_run_id=None,task_id=None,turn_id=None,tool_call_id=None,
                base_version=1,idempotency_key=str(uuid4()))
            return WidgetVersions(connection).control(ctx,wid,kind='view',preset=preset,base_period=None)
    with concurrent.futures.ThreadPoolExecutor(2) as pool:
        results=list(pool.map(change,['table','bar']))
    assert sum(r['ok'] for r in results)==1
    assert [r['code'] for r in results if not r['ok']]==['STALE_VERSION']
    assert head(db,seed,wid)['spec']['version']==2
