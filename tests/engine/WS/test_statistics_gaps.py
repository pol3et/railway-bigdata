"""SQL enforces a genuine statistics gap; no empty document retrieval is faked."""
from datetime import UTC, datetime, timedelta
import json
from pathlib import Path
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest

from tests.engine.TE.conftest import db, ctx
from railway_engine.api.stream.store import Store
from railway_engine.tools.web.offers import statistics_gap_payload


def gap(geo='HU', first='2015', last='2020'):
    return dict(version='statistics-gap-admission/1',metric_id='rail.passengers',geo=geo,
        binding_id='eurostat.rail_pa_total.ths_pas',frequency='A',period_from=first,period_to=last,
        periods=[str(y) for y in range(int(first),int(last)+1)])


def test_sql_checks_actual_missing_cells_and_all_accepted_alternatives(db,ctx):
    def check(g): return db.execute('SELECT conv._statistics_gap_uncovered(%s,%s)',(Jsonb(ctx),Jsonb(g))).fetchone()[0]
    assert check(gap()) is False  # Accepted KSH covers the held Hungary gap.
    assert check(gap('AT','2015','2020')) is False  # Primary values exist.
    assert check(gap('AT','2002','2002')) is True


def test_statistics_offer_admits_without_document_search_and_rechecks_click(db,ctx):
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Statistics gap consent'))
    request=boot|dict(client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Annual passengers'),selection=[],answer_to=None)
    admitted=stream.admit(request); c=admitted['context']; g=gap('AT','2002','2002')
    answer=dict(status='partial',reason=None,answer_type='series',claims=[],verdicts=[],coverage=[dict(
        gap=dict(metric_id=g['metric_id'],geo=g['geo'],binding_id=g['binding_id'],frequency='A',cells=[dict(period='2002')]))],
        widget_refs=[],limitations=[],question=None,next_actions=[])
    root=Path(__file__).resolve().parents[3]
    policy=json.loads((root/'config/roles.yaml').read_text())['external_search']
    policy['campaign_id']='gap-test-'+uuid4().hex
    db.execute('SELECT ops.web_policy_set(%s,%s)',(Jsonb(c),Jsonb(policy)))
    ident=str(uuid4()); p=statistics_gap_payload(c,answer,g,ident)
    offer=db.execute('SELECT conv.web_offer_put(%s,%s)',(Jsonb(c),Jsonb(p))).fetchone()[0]
    assert offer['offer_id']==ident and offer['statistics_gap']==g
    from railway_engine.calculations.contracts import validator
    public=db.execute('SELECT conv.web_search_read(%s,%s)',(Jsonb(c),Jsonb(boot|dict(offer_id=ident)))).fetchone()[0]
    validator('schema/web-search.schema.json#/$defs/Offer').validate(public['offer'])
    answer['next_actions']=[dict(kind='search_web',label='Search the web',ref=ident)]
    db.execute('SELECT conv.stream_append(%s,%s,%s)',(Jsonb(c),Jsonb(dict(type='data-answer',part_id='a:'+c['agent_run_id'],data=answer)),None))
    # A newly published primary cell invalidates the saved discovery offer.
    from db.tests.TC.conftest import Factory
    f=Factory(db)
    f.source,f.dataset,f.series=db.execute("""SELECT d.source_id,s.dataset_id,s.id FROM stats.series s JOIN core.dataset d ON d.id=s.dataset_id
        WHERE d.publisher_code='rail_pa_total' AND s.dimensions @> '{"geo":"AT","unit":"THS_PAS"}' AND s.frequency='A' LIMIT 1""").fetchone()
    capture=f.capture(datetime.now(UTC).isoformat()); edition,evidence,_=f.edition(capture=capture)
    reading=f.reading(edition); f.publish(reading,observations=[f.obs(evidence,'50',period='2002')])
    action=dict(workspace_id=c['workspace_id'],user_id=c['user_id'],**boot,offer_id=ident,offer_version=1,
        client_request_id=str(uuid4()),deadline_at=(datetime.now(UTC)+timedelta(seconds=20)).isoformat())
    with pytest.raises(psycopg.errors.SerializationFailure, match='gap changed'):
        db.execute('SELECT ops.web_reserve(%s,%s)',(Jsonb(c),Jsonb(action)))
    assert db.execute('SELECT count(*) FROM ops.external_call WHERE offer_id=%s',(ident,)).fetchone()[0]==0
