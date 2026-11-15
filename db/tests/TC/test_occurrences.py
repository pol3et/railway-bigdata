from datetime import datetime, timezone
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb


def publish(f, day, value='100', complete='partial', scope=None):
    capture = f.capture(day)
    edition, evidence, _ = f.edition(day, capture=capture, complete=complete, scope=scope)
    reading = f.reading(edition)
    f.publish(reading, observations=[] if value is None else [f.obs(evidence, value)], scope_evidence_id=str(evidence))
    return edition, reading, capture


def repeat(f, capture, day='2026-03-01', outcome='unchanged', request='fixture'):
    return f.scalar("""INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,
      outcome,artifact_sha,prior_fetch_id,captured_at,http_status)
      VALUES (%s,%s,'https://example.invalid/fixture','{}','manual','http',%s,%s,%s,%s,%s) RETURNING id""",
      (f.source, request, outcome, capture[2], capture[0], day, 304 if outcome == 'not_modified' else 200))


def test_u1_return_to_a_without_reparse(f):
    a, rd, cap = publish(f, '2026-01-01')
    publish(f, '2026-02-01', '98')
    returned = repeat(f, cap)
    assert [f.at(day)[0][1] for day in ['2026-01-15', '2026-02-15', '2026-03-15']] == [100, 98, 100]
    assert f.scalar('SELECT count(*) FROM core.edition') == 2
    assert f.scalar('SELECT count(*) FROM core.edition_capture WHERE edition_id=%s', (a,)) == 2
    assert f.scalar('SELECT captured_at FROM core.edition WHERE id=%s', (a,)) == datetime(2026,1,1,tzinfo=timezone.utc)
    rows = f.db.execute('SELECT * FROM agent_v.observation_occurrences(%s,%s)', ('infinity','infinity')).fetchall()
    assert rows == [(f.at()[0][0], rd, returned)]


@pytest.mark.parametrize('outcome', ['new_bytes', 'unchanged', 'not_modified'])
def test_u2_every_successful_fetch_is_an_occurrence(f, outcome):
    a, _, cap = publish(f, '2026-01-01')
    repeat(f, cap, outcome=outcome)
    assert f.scalar('SELECT count(*) FROM core.edition_capture WHERE edition_id=%s', (a,)) == 2
    assert f.scalar('SELECT count(*) FROM stats.observation') == 1
    b, _, _ = publish(f, '2026-04-01')  # changed bytes such as LOAD_DATE
    assert b != a


def test_u3_absent_then_present_then_absent(f):
    scope = {'series_ids':[str(f.series)], 'period_keys':['2023']}
    a, _, cap = publish(f, '2026-01-01', None, 'complete_scoped', scope)
    publish(f, '2026-02-01', '100')
    assert len(f.at()) == 1
    repeat(f, cap)
    assert f.at() == []


def test_u3_present_absent_present(f):
    _, _, cap = publish(f, '2026-01-01')
    scope = {'series_ids':[str(f.series)], 'period_keys':['2023']}
    publish(f, '2026-02-01', None, 'complete_scoped', scope)
    assert f.at() == []
    repeat(f, cap)
    assert f.at()[0][1] == 100


def test_u4_partial_and_failed_do_not_withdraw(f):
    publish(f, '2026-01-01')
    publish(f, '2026-02-01', None)
    f.scalar("""INSERT INTO raw.fetch(source_id,request_key,requested_uri,request,trigger,capture_kind,outcome,captured_at)
      VALUES (%s,'fixture','https://example.invalid','{}','manual','http','failed','2026-03-01') RETURNING id""", (f.source,))
    assert f.at()[0][1] == 100
    assert f.scalar('SELECT count(*) FROM core.edition_capture') == 2


def test_u5_request_isolation(f):
    a, _, cap = publish(f, '2026-01-01')
    other = repeat(f, cap, request='different-scope')
    assert f.scalar('SELECT count(*) FROM core.edition_capture WHERE fetch_id=%s', (other,)) == 0
    with pytest.raises(psycopg.errors.CheckViolation), f.db.transaction():
        f.scalar('SELECT core.bind_capture(%s,%s)', (a, other))


def test_u6_registration_retry(f):
    a, _, cap = publish(f, '2026-01-01')
    later = repeat(f, cap)
    assert f.edition(capture=(later, cap[1], cap[2]))[0] == a
    assert f.edition(capture=(later, cap[1], cap[2]))[0] == a
    assert f.scalar('SELECT count(*) FROM core.edition_capture') == 2
    with pytest.raises(psycopg.Error), f.db.transaction():
        f.db.execute('DELETE FROM core.edition_capture')


def test_u7_provenance_uses_selected_membership(f):
    publish(f, '2026-01-01')
    _, reading, cap = publish(f, '2026-02-01')
    obs = f.at()[0][0]
    selection = [dict(record_id=str(obs), reading_id=str(reading), fetch_id=str(cap[0]))]
    row = f.scalar('SELECT agent_v.record_captures(%s::jsonb)', (Jsonb(selection),))[0]
    assert row['reading_id'] == str(reading)
    assert row['fetch_id'] == str(cap[0])
    assert row['evidence_id'] == str(cap[1])
    assert row['record']['known_from'].startswith('2026-01-01')
    selection[0]['fetch_id'] = str(uuid4())
    with pytest.raises(psycopg.Error), f.db.transaction():
        f.scalar('SELECT agent_v.record_captures(%s::jsonb)', (Jsonb(selection),))


def test_record_reappearance_and_empty_complete_scope(f):
    def record(day, value=None, complete='partial'):
        cap=f.capture(day)
        e,ev,_=f.edition(day,capture=cap,complete=complete,scope={'lineage_keys':['item']})
        records=[] if value is None else [dict(kind='entity',lineage_key='item',evidence_id=str(ev),
            data=dict(entity_type='project'))]
        f.publish(f.reading(e),records=records,scope_evidence_id=str(ev))
        return cap
    empty=record('2026-01-01',complete='complete_scoped')
    a=record('2026-02-01','A')
    assert f.scalar("SELECT count(*) FROM core.records_at('infinity','infinity')")==1
    repeat(f,empty)
    assert f.scalar("SELECT count(*) FROM core.records_at('infinity','infinity')")==0
    repeat(f,a,'2026-04-01')
    assert f.scalar("SELECT count(*) FROM core.records_at('infinity','infinity')")==1


def test_other_source_same_bytes_does_not_associate(f):
    from .conftest import Factory
    _,_,cap=publish(f,'2026-01-01')
    other=Factory(f.db)
    foreign=repeat(other,(None,cap[1],cap[2]))
    assert f.scalar('SELECT count(*) FROM core.edition_capture WHERE fetch_id=%s',(foreign,))==0


def test_scope_and_completeness_cannot_silently_reuse_edition(f):
    _,_,cap=publish(f,'2026-01-01')
    with pytest.raises(psycopg.Error), f.db.transaction():
        f.edition(capture=cap,complete='complete_scoped',scope={'series_ids':[str(f.series)],'period_keys':['2023']})


def test_actual_recapture_of_inherited_edition_restores_state_without_rewriting_clock(f):
    cap=f.capture('2026-01-01')
    edition,ev,_=f.edition('2026-01-01',capture=cap,basis='inherited_unverified')
    f.publish(f.reading(edition),observations=[f.obs(ev)])
    publish(f,'2026-02-01','98')
    repeat(f,cap)
    assert f.at()[0][1]==100
    assert f.at()[0][4]=='inherited_unverified'
    assert f.at()[0][3]==datetime(2026,1,1,tzinfo=timezone.utc)
