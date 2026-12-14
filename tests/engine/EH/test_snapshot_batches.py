"""Full-corpus verification keeps each SQL read below the existing role limit."""
from contextlib import contextmanager
import pytest


def test_snapshot_batches_preserve_every_pin_and_sql_order():
    from railway_engine.evaluation.checkpoint.corpus import read_current_snapshot
    calls=[]
    class Result:
        def __init__(self,value):self.value=value
        def fetchone(self):return (self.value,)
    class Database:
        @contextmanager
        def transaction(self):
            calls.append('begin');yield;calls.append('commit')
        def execute(self,sql,args=()):
            if sql.startswith('SET TRANSACTION'):
                assert 'REPEATABLE READ READ ONLY' in sql;return
            assert 'eval.snapshot' in sql
            assert len(args[0])<=2,'existing role cancels large statements'
            calls.append(list(args[0]))
            entries=[dict(record_id=None if i.startswith('p') else i,passage_id=i if i.startswith('p') else None) for i in args[0]]
            return Result(dict(source_asof='cut',system_asof='cut',entries=entries,catalogue_ids=['binding'],decision_ids=[]))
    result=read_current_snapshot(Database(),['r2','p2','r1','p1','r1'],batch_size=2)
    assert calls==['begin',['p1','p2'],['r1','r2'],'commit']
    assert [(r['record_id'],r['passage_id']) for r in result['entries']]==[('r1',None),('r2',None),(None,'p1'),(None,'p2')]
    assert result['catalogue_ids']==['binding']


def test_empty_snapshot_still_verifies_the_catalogue():
    from railway_engine.evaluation.checkpoint.corpus import read_current_snapshot
    class Result:
        def fetchone(self):return ({'entries':[],'catalogue_ids':['accepted'],'decision_ids':[]},)
    class Database:
        @contextmanager
        def transaction(self):yield
        def execute(self,sql,args=()):
            if sql.startswith('SET TRANSACTION'):return
            assert args==([],);return Result()
    assert read_current_snapshot(Database(),[])['catalogue_ids']==['accepted']


def test_full_source_set_avoids_repeating_fixed_snapshot_work_per_small_page():
    from railway_engine.evaluation.checkpoint.corpus import read_current_snapshot
    calls=[]
    class Result:
        def fetchone(self):return ({'entries':[],'catalogue_ids':[],'decision_ids':[]},)
    class Database:
        @contextmanager
        def transaction(self):yield
        def execute(self,sql,args=()):
            if sql.startswith('SET TRANSACTION'):return
            assert len(args[0])<=4096
            calls.append(args[0]);return Result()
    ids=[str(i) for i in range(17105)]
    read_current_snapshot(Database(),ids)
    # Each statement repeats temporal membership selection. At the measured
    # fixed overhead, many tiny pages consume the whole 45-second turn.
    assert len(calls)<=10
    assert sorted(i for batch in calls for i in batch)==sorted(ids)
