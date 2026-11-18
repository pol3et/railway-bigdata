"""Scoped membership keeps K7 and captures use one transaction snapshot."""
from datetime import UTC, datetime, timedelta
from uuid import uuid4
import psycopg
import pytest
from db.tests.TC.conftest import Factory
from db.tests.TC.test_occurrences import publish, repeat
from tests.engine.SS.fixtures import freeze_planned
from railway_engine.tools.evidence.snapshot import load
from tests.engine.SS.fixtures import QUESTION, expiry


@pytest.mark.parametrize('kind', ['return','absence','partial'])
def test_scoped_membership_matches_occurrence_rules(db, kind):
    with db.transaction():
        f=Factory(db)
        _,_,cap=publish(f,'2026-01-01','100')
        scope={'series_ids':[str(f.series)],'period_keys':['2023']}
        publish(f,'2026-02-01', '98' if kind=='return' else None,
                'complete_scoped' if kind=='absence' else 'partial',scope)
        def rows():
            return db.execute("SELECT observation_id,state,fetch_id FROM serve._statistics_memberships(%s,'infinity','infinity')",([f.series],)).fetchall()
        assert rows()[0][1] == ('absent' if kind=='absence' else 'present')
        if kind != 'partial':
            returned=repeat(f,cap)
            assert rows()==[(f.at()[0][0],'present',returned)]
        else:
            assert rows()==[(f.at()[0][0],'present',cap[0])]


def test_publication_during_preparation_is_outside_snapshot(db, ctx, monkeypatch):
    from railway_engine.ask import runtime as module
    from tests.engine.TF.fixtures import context
    original=module._read_catalogue
    retired=[]
    def publish_after_route(*args, **kwargs):
        if retired:return original(*args,**kwargs)
        with psycopg.connect(db.info.dsn,autocommit=True) as other:
            retired.append(str(other.execute("""INSERT INTO catalog.term(id,term,language,target_kind,target_key,is_default,weight,origin,version,status,recorded_at)
              SELECT %s::uuid,term,language,target_kind,target_key,is_default,weight,origin,version+1,'retired',clock_timestamp()
              FROM catalog.term WHERE term='Hungary' AND status='accepted' RETURNING id""",(uuid4(),)).fetchone()[0]))
        return original(*args, **kwargs)
    monkeypatch.setattr(module,'_read_catalogue',publish_after_route)
    frozen=freeze_planned(db,ctx)
    handle=frozen.manifest_handle
    old=load(db,ctx,handle)
    assert not set(retired) & set(old['identity_manifest']['catalogue']['terms'])
    assert any(t['term']=='Hungary' for t in old['catalogue']['terms'])
    monkeypatch.setattr(module,'_read_catalogue',original)
    # New transaction sees the retired alias. Saved task remains independently readable.
    fresh=context(db)
    from railway_engine.tools.evidence.scoped import routing_candidates
    assert not any(t['term']=='Hungary' for t in routing_candidates(db,fresh)['terms'])
    assert load(db,ctx,handle)==old
