"""A provider upgrade must preserve already-saved Tavily receipts and consent."""
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

from infra.containers.platform_ops import migrate
from infra.containers.test_support import migrated_test_database
from railway_engine.calculations.contracts import validator
from .test_ledger import ROOT, call, reserve, settle
from .test_provider import QUERY


def test_saved_tavily_offer_reads_after_provider_migration():
    with migrated_test_database(None,'postgresql://postgres@127.0.0.1:55430/postgres',through='0049a_model_routing.sql') as url:
        with psycopg.connect(url,autocommit=True) as db:
            c=dict(workspace_id=str(db.execute('SELECT id FROM app.workspace LIMIT 1').fetchone()[0]),
                   user_id=str(db.execute('SELECT id FROM app.user_account LIMIT 1').fetchone()[0]))
            old=dict(campaign_id='old-web',session_searches=3,campaign_credits=50,call_credits=2,concurrency=1)
            call(db,'ops.web_policy_set',c,old)
            boot=call(db,'conv.stream_bootstrap',c,dict(client_request_id=str(uuid4()),title='Saved old offer'))
            req=boot|dict(client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text='Why?'),selection=[],answer_to=None)
            run=db.execute('SELECT conv.stream_admit(%s,%s,%s)',(Jsonb(c),Jsonb(req),datetime.now(UTC)+timedelta(seconds=45))).fetchone()[0]
            answer=dict(status='partial',reason=None,answer_type='passage',claims=[],verdicts=[],coverage=[],widget_refs=[],limitations=[],question=None,next_actions=[])
            offer=call(db,'conv.web_offer_put',run['context'],dict(source_run_id=run['run_id'],answer=answer,
                query=QUERY,numbers_checked=True,retrieval_ok=True,passage_count=0,coverage_state='not_covered'))
            answer['next_actions']=[dict(kind='search_web',label='Search the web',ref=offer['offer_id'])]
            db.execute('SELECT conv.stream_append(%s,%s,%s)',(Jsonb(run['context']),Jsonb(dict(type='data-answer',part_id='answer',data=answer)),None))
            a=c|boot|dict(offer_id=offer['offer_id'],offer_version=1,client_request_id=str(uuid4()),deadline_at=(datetime.now(UTC)+timedelta(seconds=20)).isoformat())
            original=settle(db,c,reserve(db,c,a))
        migrate(ROOT,url)
        with psycopg.connect(url,autocommit=True) as db:
            view=call(db,'conv.web_search_read',c,{k:a[k] for k in ('conversation_id','report_id','offer_id')})
            validator('schema/web-search.schema.json#/$defs/SearchView').validate(view)
            assert view['attempts']==[original] and view['availability']=='unavailable'
            assert view['budget']['provider']=='tavily' and view['budget']['call_credits']==2
            assert reserve(db,c,a)['dispatch'] is False
