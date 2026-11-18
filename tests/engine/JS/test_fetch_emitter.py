"""Real scoped result lineage, Ask publication and held-source offers."""
import asyncio
from datetime import UTC, datetime, timedelta
import time
from uuid import uuid4

import psycopg
import pytest
from psycopg.types.json import Jsonb

from tests.engine.TE.conftest import db
from tests.engine.AP.test_statistics_ports import ports, request, QUESTION
from railway_engine.api.stream.store import Store
from railway_engine.rules.types import SkillPolicy, EXECUTABLE_OPERATIONS


@pytest.fixture
def prepared(db):
    scope=dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
        user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]))
    store=Store(db.info.dsn,db.info.dsn,**scope)
    boot=store.bootstrap(dict(client_request_id=str(uuid4()),title='Synthetic checked source lineage'))
    message=boot|dict(client_request_id=str(uuid4()),message=dict(id=str(uuid4()),text=QUESTION),selection=[],answer_to=None)
    ctx=store.admit(message)['context']
    p=ports(db)
    ctx=asyncio.run(p.record(ctx,1,'compile_statistics',{}))
    policy=SkillPolicy('statistics','1.3',EXECUTABLE_OPERATIONS,('plan',),'a'*64)
    frozen=asyncio.run(p.compile_statistics(ctx,request(),question=QUESTION,trusted_context={},skill=policy))
    stored=asyncio.run(p.execute_statistics(ctx,frozen))
    record=stored.sources[0]['table'][0]['row_id']
    def link(origin='document_link',record_id=record,**extra):
        return str(db.execute('''INSERT INTO acq.link_ref(url,host,origin,found_in_record_id,locator,first_seen_at)
            VALUES('https://public.example/linked.pdf','public.example',%s,%s,'{}',%s) RETURNING link_id''',
            (origin,record_id,extra.get('seen',datetime(2020,1,1,tzinfo=UTC)))).fetchone()[0])
    good=link();link(origin='user_message');link(record_id=None,origin='registry_candidate')
    link(seen=datetime.now(UTC)+timedelta(days=1))
    return p,ctx,boot,frozen,stored,good


def candidates(db,ctx,frozen,handles):
    with db.transaction():
        db.execute('SET LOCAL ROLE rail_agent_writer')
        return db.execute('SELECT conv.fetch_offer_candidates(%s,%s)',
            (Jsonb(ctx),Jsonb(dict(pipeline_sha256=frozen.pipeline.sha256,handles=handles)))).fetchone()[0]


def test_candidates_use_checked_lineage_and_exclude_unheld_or_late_links(db,prepared):
    _,ctx,_,frozen,stored,good=prepared
    assert candidates(db,ctx,frozen,[stored.sources[0]['handle']])==[good]
    assert candidates(db,ctx,frozen,[])==[]


def test_foreign_or_missing_result_handles_are_rejected(db,prepared):
    _,ctx,_,frozen,stored,_=prepared
    other=db.execute('SELECT conv.stream_bootstrap(%s,%s)',
        (Jsonb({k:ctx[k] for k in ('workspace_id','user_id')}),Jsonb(dict(client_request_id=str(uuid4()),title='Other owned conversation')))).fetchone()[0]
    for bad in [ctx|{'workspace_id':str(uuid4())},ctx|{'conversation_id':str(uuid4())},ctx|{'conversation_id':other['conversation_id']}]:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            candidates(db,bad,frozen,[stored.sources[0]['handle']])
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        candidates(db,ctx,frozen,['h_'+'0'*32])


def test_checked_answer_and_fetch_offer_are_published_atomically(db,prepared):
    from railway_engine.runtime.loop.chips import publish_reading
    from railway_engine.runtime.loop.turn_state import TurnState, BudgetedPorts
    from railway_engine.runtime.loop.offers import build_offers
    p,ctx,boot,frozen,stored,good=prepared
    async def preview(value):
        return await p.preview_statistics(ctx,value,question=QUESTION,trusted_context={},
            skill=SkillPolicy('statistics','1.3',EXECUTABLE_OPERATIONS,('plan',),'a'*64))
    offers=[o for o in asyncio.run(build_offers(frozen.pipeline,preview)) if o['kind']!='suggestion']
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    answer=dict(status='partial',reason=None,answer_type='coverage',claims=[],verdicts=[],coverage=[],
        widget_refs=[],limitations=['Synthetic result fixture.'],question=None,next_actions=[])
    ref,events=asyncio.run(publish_reading(BudgetedPorts(p,turn),boot,ctx,frozen.pipeline,offers,dict(question=QUESTION,trusted_context={}),
        turn=turn,answer=answer,fetch_handles=[stored.sources[0]['handle']]))
    saved=next(e for e in events if e['type']=='data-answer')
    assert len(saved['data']['next_actions'])==1
    offer_id=saved['data']['next_actions'][0]['ref']
    offer=db.execute('SELECT conv.fetch_offer_get(%s,%s,%s)',(Jsonb(ctx),ctx['conversation_id'],offer_id)).fetchone()[0]
    assert offer['link_id']==good and offer['stored_ask_ref']==ref
    patch=db.execute('SELECT patch FROM conv.ask_patch WHERE patch_id=%s',(offer['patch_ref'],)).fetchone()[0]
    assert patch=={}
    assert not next(e for e in events if e['type']=='data-suggestions')['data']['items']
    assert answer['next_actions']==[], 'Publication must not rewrite the checked input'


def test_publication_failure_leaves_no_ask_offer_or_answer(db,prepared,monkeypatch):
    from railway_engine.api.evidence import fetch_offers
    from railway_engine.runtime.loop.chips import publish_reading
    from railway_engine.runtime.loop.turn_state import TurnState,BudgetedPorts
    p,ctx,boot,frozen,stored,_=prepared
    original=fetch_offers.attach
    def crash(*args):
        original(*args)
        raise RuntimeError('Synthetic failure after registering the source offer')
    monkeypatch.setattr(fetch_offers,'attach',crash)
    # Isolate atomic storage; interpretation projection is covered above.
    monkeypatch.setattr('railway_engine.runtime.loop.presentation.presentation_parts',lambda *a,**k:{})
    answer=dict(status='partial',reason=None,answer_type='coverage',claims=[],verdicts=[],coverage=[],
        widget_refs=[],limitations=[],question=None,next_actions=[])
    turn=TurnState(deadline=time.monotonic()+45,cancel=asyncio.Event())
    with pytest.raises(RuntimeError,match='Synthetic failure'):
        asyncio.run(publish_reading(BudgetedPorts(p,turn),boot,ctx,frozen.pipeline,[],
            dict(question=QUESTION,trusted_context={}),turn=turn,answer=answer,
            fetch_handles=[stored.sources[0]['handle']]))
    for table,column in [('conv.ask_version','origin_run_id'),('acq.fetch_offer','origin_run_id'),('conv.stream_event','run_id')]:
        assert db.execute('SELECT count(*) FROM '+table+' WHERE '+column+'=%s',(ctx['agent_run_id'],)).fetchone()[0]==0
