"""Synthetic answer intent with a real compiler; never live-dataset evidence."""
import time
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb


def publish_offer(jobs, context, report_id, link_id, *, snapshot=None, finish=True):
    from railway_engine.api.stream.ask_store import AskStore, Caller
    from railway_engine.ask.compile import compile_ask
    from railway_engine.ask.catalogue import ReferenceData
    from railway_engine.runtime.lifecycle import terminal
    from tests.engine.AP.fixtures import ask, snapshot as fixture_snapshot, Q1, TERRITORIES
    pipeline = compile_ask(ask(), snapshot or fixture_snapshot(), question=Q1,
        reference=ReferenceData(territories=TERRITORIES))
    patch = dict(patch_id=str(uuid4()), kind='suggestion', label='Ask again',
        patch_format='ask-field-merge/1', patch={}, validation='compiled',
        proof=[dict(patch={},pipeline_sha256=pipeline.sha256,
                    snapshot_sha256=pipeline.snapshot_sha256,observed_cells=pipeline.coverage['observed'])])
    with psycopg.connect(jobs.dsn,autocommit=True) as db, db.transaction():
        ref = AskStore(db).publish(Caller(context,report_id,time.monotonic()+45),
            report_id,pipeline,dict(question=Q1,trusted_context={}),[patch])
        offer = dict(offer_id=str(uuid4()),workspace_id=context['workspace_id'],
            conversation_id=context['conversation_id'],origin_run_id=context['agent_run_id'],
            link_id=link_id,snapshot_sha256=pipeline.snapshot_sha256,stored_ask_ref=ref,patch_ref=patch['patch_id'])
        db.execute('SELECT conv.fetch_offer_put(%s,%s)',(Jsonb(context),Jsonb(offer)))
        answer = dict(status='partial',reason='pending_fetch',answer_type='coverage',
            claims=[],verdicts=[],coverage=[],widget_refs=[],limitations=['Synthetic intent; not a production offer.'],
            question=None,next_actions=[dict(kind='fetch_source',label='Fetch source',ref=offer['offer_id'])])
        from railway_engine.calculations.contracts import validator
        validator('schema/answer.schema.json').validate(answer)
        db.execute('SELECT conv.stream_append(%s,%s,NULL)',(Jsonb(context),
            Jsonb(dict(seq=1,part_id='a:'+context['agent_run_id'],type='data-answer',data=answer))))
    if finish:
        with jobs.connection() as db:
            db.execute('SELECT conv.stream_finish(%s,%s)',(Jsonb(context),
                Jsonb(terminal(context['agent_run_id'],'completed','fetch-fixture'))))
    return offer
