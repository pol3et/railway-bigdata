from datetime import datetime, timezone, timedelta
from decimal import Decimal
import psycopg
import pytest
from psycopg.types.json import Jsonb


def test_source_revision_100_then_98(f):
    e1, ev1, _ = f.edition('2026-01-01')
    r1 = f.reading(e1)
    t1 = f.publish(r1, observations=[f.obs(ev1)])
    e2, ev2, _ = f.edition('2026-02-01')
    r2 = f.reading(e2)
    t2 = f.publish(r2, observations=[f.obs(ev2,'98')])
    assert f.at('2026-01-15')[0][1] == 100
    assert f.at('2026-02-15')[0][1] == 98
    assert f.at('2026-02-15',t1)[0][1] == 100
    assert t2 > t1
    assert f.scalar('SELECT count(*) FROM stats.observation') == 2


def test_reparse_same_capture_new_system_time(f):
    e, ev, _ = f.edition()
    r1, r2 = f.reading(e), f.reading(e,'2')
    t1 = f.publish(r1, observations=[f.obs(ev,'100')])
    old = f.at()[0]
    t2 = f.publish(r2, observations=[f.obs(ev,'100.0000000000000001')])
    new = f.at()[0]
    assert old[3] == new[3] == datetime(2026,1,1,tzinfo=timezone.utc)
    assert old[0] != new[0]
    assert f.at(system=t1)[0][1] == 100
    assert f.at(system=t2)[0][1] == Decimal('100.0000000000000001')
    assert f.scalar('SELECT supersedes_reading_id FROM core.reading WHERE id=%s',(r2,)) == r1


def test_unchanged_fetch_does_not_move_known_from(f):
    capture = f.capture()
    e, ev, sha = f.edition(capture=capture)
    f.publish(f.reading(e), observations=[f.obs(ev)])
    repeat = f.capture('2026-02-01',outcome='unchanged',prior=capture[0],sha=sha)
    assert f.edition('2026-02-01',capture=repeat)[0] == e
    assert f.scalar('SELECT count(*) FROM core.edition') == 1
    assert f.at()[0][3] == datetime(2026,1,1,tzinfo=timezone.utc)


def test_complete_scope_withdraws(f):
    e, ev, _ = f.edition()
    f.publish(f.reading(e), observations=[f.obs(ev),f.obs(ev,'90','2022')])
    e2, ev2, _ = f.edition('2026-02-01',complete='complete_scoped',scope={'series_ids':[str(f.series)],'period_keys':['2023']})
    f.publish(f.reading(e2), scope_evidence_id=str(ev2))
    assert [row[1] for row in f.at()] == [90]
    assert f.scalar("SELECT count(*) FROM stats.edition_observation WHERE state='absent'") == 1
    assert len(f.at('2026-01-15')) == 2


@pytest.mark.parametrize('completeness',['partial','unknown'])
def test_partial_scope_withdraws_nothing(f,completeness):
    e, ev, _ = f.edition()
    f.publish(f.reading(e), observations=[f.obs(ev)])
    e2, _, _ = f.edition('2026-02-01',complete=completeness,scope={'series_ids':[str(f.series)],'period_keys':['2023']})
    f.publish(f.reading(e2))
    assert f.at()[0][1] == 100
    assert f.scalar("SELECT count(*) FROM stats.edition_observation WHERE state='absent'") == 0


def test_failed_publish_is_atomic(f, db):
    e, ev, _ = f.edition()
    r = f.reading(e)
    with pytest.raises(psycopg.errors.CheckViolation,match='observation_value_xor_reason'), db.transaction():
        f.publish(r, observations=[f.obs(ev),f.obs(ev,'2','2022',missing_reason='not_observed')])
    assert f.scalar('SELECT status FROM core.reading WHERE id=%s',(r,)) == 'running'
    assert f.scalar('SELECT count(*) FROM core.record') == 0
    assert f.scalar('SELECT count(*) FROM stats.edition_observation') == 0
    assert f.at() == []


def test_numeric_raw_lexeme_preserved(f):
    e, ev, _ = f.edition()
    o = f.obs(ev,'12345678901234567890.12345678901234567890',flags=['p','b','unknown'])
    o.update(value_raw='12 345 678 901 234 567 890,12345678901234567890',value_status='provisional',cell_flags=['break'])
    f.publish(f.reading(e), observations=[o])
    row = f.at()[0]
    assert row[1] == Decimal(o['value_num'])
    assert row[2] == o['value_raw']
    assert f.scalar('SELECT flags FROM stats.observation') == ['p','b','unknown']


def test_unchanged_cell_reuses_observation_but_new_membership(f):
    e, ev, _ = f.edition()
    f.publish(f.reading(e), observations=[f.obs(ev)])
    original = f.at()[0]
    e2, ev2, _ = f.edition('2026-02-01')
    f.publish(f.reading(e2), observations=[f.obs(ev2)])
    current = f.at()[0]
    assert current[0] == original[0]
    assert current[3] > original[3]
    assert current[5] == ev2
    assert f.scalar('SELECT count(*) FROM stats.observation') == 1
    assert f.scalar('SELECT count(*) FROM stats.edition_observation') == 2


def test_shadow_reading_never_served(f):
    e, ev, _ = f.edition()
    f.publish(f.reading(e), observations=[f.obs(ev)])
    f.publish(f.reading(e,'2','shadow'),observations=[f.obs(ev,'999')])
    assert f.at()[0][1] == 100


@pytest.mark.parametrize('basis',['inherited','inherited_unverified','import_time'])
def test_inherited_basis_and_publisher_date_are_separate(f,basis):
    e, ev, _ = f.edition(basis=basis,publisher='2025-01-01')
    f.publish(f.reading(e), observations=[f.obs(ev)])
    assert f.at('2025-06-01') == []
    assert f.at()[0][4] == basis
    assert f.at('2025-06-01',basis='publisher_dated')[0][1] == 100


@pytest.mark.parametrize('period,expected',[('2024','[2024-01-01,2025-01-01)'),('2024-Q1','[2024-01-01,2024-04-01)'),('2024-02','[2024-02-01,2024-03-01)')])
def test_period_range(f,period,expected):
    assert f.scalar('SELECT stats.period_range(%s)::text',(period,)) == expected


@pytest.mark.parametrize('period',['2023-Q5','2023-13','2023-1','2023x','0000'])
def test_bad_period_rejected(f,db,period):
    with pytest.raises(psycopg.Error), db.transaction():
        f.scalar('SELECT stats.period_range(%s)',(period,))
