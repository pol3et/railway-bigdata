"""Missing measures share M41's parent-answer, consent and freshness checks."""
import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from tests.engine.TE.conftest import db, ctx
from tests.engine.RL.test_unheld_measure import RECORDED, reading, setup
from tests.engine.RL.test_planner_runtime import run_request, text_request


def offered(db, ctx):
    stream, boot, ids=setup(db,ctx)
    events, live, _, _=asyncio.run(run_request(db,stream,text_request(boot,RECORDED['question']),
        [dict(name='report_not_held',arguments=reading(RECORDED['variants'][0],ids))],route='refusal'))
    assert events[-1]['data']['finish_reason']=='MEASURE_NOT_HELD',events
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    offer=next(a['ref'] for a in answer['next_actions'] if a['kind']=='search_web')
    action=dict(workspace_id=live['workspace_id'],user_id=live['user_id'],**boot,offer_id=offer,offer_version=1,
        client_request_id=str(uuid4()),deadline_at=(datetime.now(UTC)+timedelta(seconds=20)).isoformat())
    return live, answer, action


def test_unheld_measure_requires_consent_and_duplicate_click_never_dispatches_twice(db,ctx):
    live, answer, action=offered(db,ctx)
    assert db.execute('SELECT count(*) FROM ops.external_call').fetchone()[0]==0
    result=db.execute('SELECT ops.web_reserve(%s,%s)',(Jsonb(live),Jsonb(action))).fetchone()[0]
    assert result['dispatch'] is True
    assert 'Km of rails' in result['query']['query'] and 'explanations' in result['query']['query']
    retry=db.execute('SELECT ops.web_reserve(%s,%s)',(Jsonb(live),Jsonb(action))).fetchone()[0]
    assert retry['dispatch'] is False
    assert db.execute('SELECT count(*) FROM ops.external_call').fetchone()[0]==1


def test_new_catalogue_measure_invalidates_saved_discovery_before_spend(db,ctx):
    live, answer, action=offered(db,ctx)
    db.execute("""INSERT INTO catalog.metric(metric_key,version,label,definition,semantics_id,status)
        SELECT 'rail.network_length',1,'Rail network length','Synthetic new accepted definition',semantics_id,'accepted'
        FROM catalog.metric WHERE status='accepted' LIMIT 1""")
    with pytest.raises(psycopg.errors.SerializationFailure,match='gap changed'):
        db.execute('SELECT ops.web_reserve(%s,%s)',(Jsonb(live),Jsonb(action)))
    assert db.execute('SELECT count(*) FROM ops.external_call').fetchone()[0]==0


@pytest.mark.parametrize('damage',['unheard','wrong_geo','wrong_versions','exact_held'])
def test_sql_rechecks_unheld_admission_not_just_host_boolean(db,ctx,damage):
    live, answer, action=offered(db,ctx)
    gap=dict(answer['unheld_measure'])
    if damage=='unheard':gap['heard']='unrequested phrase'
    if damage=='wrong_geo':gap['geo']='HU'
    if damage=='wrong_versions':gap['metric_versions']=[]
    if damage=='exact_held':gap['measure']='rail.passengers'
    assert db.execute('SELECT conv._statistics_gap_uncovered(%s,%s)',(Jsonb(live),Jsonb(gap))).fetchone()[0] is False
