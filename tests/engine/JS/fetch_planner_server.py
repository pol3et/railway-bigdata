"""Controlled planner transport over real HTTP/SQL; never live language proof."""
import argparse
from datetime import UTC, datetime
import importlib.util
import json
import os
from pathlib import Path
import shutil
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb

ROOT=Path(__file__).resolve().parents[3]
QUESTION='rail passenger kilometres in Austria from 2010 to 2014'


def interpretation():
    from tests.engine.AP.fixtures import ask
    value=ask(2)
    value.update(geos=[{'id':'AT','from':{'heard':'Austria'}}],geo_set=None,highlight=[],
        period={'from':'2010','to':'2014','origin':{'heard':'2010 to 2014'}},
        steps=[{'op':'change.pct','from':'2010','to':'2014','by':'geo'}],
        outputs=[{'show':'series'},{'show':'step','step':0}])
    return value


def prepare(out,data):
    from railway_engine.api.stream.store import Store
    from railway_engine.catalogue.reference import accept_reference
    from railway_engine.models.composition import scripted_profile,profile_identity,identity_sha256
    from railway_engine.ask.wire import planning_schema_sha256
    url='postgresql://rail_migrator@127.0.0.1:55502/railway'
    fixture=data/('planner-fixture-'+uuid4().hex);fixture.mkdir()
    with psycopg.connect(url,autocommit=True) as db:
        spec=importlib.util.spec_from_file_location('fetch_publisher_fixtures',ROOT/'db/tests/K/helpers.py')
        helper=importlib.util.module_from_spec(spec);spec.loader.exec_module(helper)
        helper.publish_sources(db,fixture)
        shutil.copytree(fixture/'raw',data/'raw',dirs_exist_ok=True)
        accept_reference(db,**helper.actor(db))
        scope=dict(workspace_id=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0]),
            user_id=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0]))
        source=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
        held=db.execute("SELECT url,host,locator FROM acq.link_ref WHERE locator->>'seed_id'='koralm-grant-fiche'").fetchone()
        record=db.execute('''SELECT o.id FROM stats.observation o JOIN stats.series s ON s.id=o.series_id
            JOIN core.dataset d ON d.id=s.dataset_id WHERE d.publisher_code='rail_pa_total'
            AND s.dimensions @> '{"geo":"AT","unit":"MIO_PKM"}' AND o.period_key='2010' LIMIT 1''').fetchone()[0]
        link=str(db.execute('''INSERT INTO acq.link_ref(url,host,origin,found_in_record_id,locator)
            VALUES(%s,%s,'document_link',%s,%s) RETURNING link_id''',
            (held[0],held[1],record,Jsonb(held[2]|{'fixture':'Synthetic linked-source lineage; not numeric evidence from this PDF.'}))).fetchone()[0])
    store=Store(url,url,**scope)
    boot=store.bootstrap(dict(client_request_id=str(uuid4()),title='Synthetic publisher fixtures · production fetch flow'))
    value=scope|boot|dict(source_id=source,link_id=link,question=QUESTION,
        note='Fixture statistics and explicit synthetic link lineage; real planner/emitter, public PDF transport/parser and stored retry. No numeric extraction from PDF claimed.')
    (out/'system-scope.json').write_text(json.dumps(value,indent=2)+'\n')
    profile=scripted_profile()
    record=dict(profile_identity(profile),schema_version=2,identity_sha256=identity_sha256(profile),qualified_at=datetime.now(UTC).isoformat(),
        outcomes=dict(tool_calling=True,named_tool_choice=True,forced_final=True,forced_route=True,usage_fields=True,
            forced_plan=True,input_token_upper_bound=262144,concurrency=1),measurements=[],planning_schema_sha256=planning_schema_sha256(),
        limitation='Controlled strict transport fixture; no live model qualification.')
    (out/'planner-qualification.json').write_text(json.dumps(record,indent=2)+'\n')
    print(json.dumps(dict(report_id=boot['report_id'],synthetic_link_lineage=True,source_offer_seeded=False)))


def serve(out):
    import uvicorn
    from railway_engine.api.stream.http import create_app
    from railway_engine.api.stream.store import Store
    from railway_engine.ask.wire import encode_ask
    from railway_engine.evaluation.agentic.transport import ScriptedTransport
    from railway_engine.runtime.loop import ports
    from railway_engine.runtime.loop.service import run_turn
    scope=json.loads((out/'system-scope.json').read_text())
    original=ports.Gateway
    active={'action':False}
    class FixtureGateway(original):
        def __init__(self,*args,**kwargs):
            with (out/'gateway-constructions.jsonl').open('a') as log:log.write(json.dumps(dict(action=active['action']))+'\n')
            if active['action']:raise AssertionError('Stored retry must not construct a model gateway')
            steps=[dict(name='catalogue_search',arguments={'lookups':[{'kind':'metric','text':'rail.passenger_km'}]}),
                dict(name='submit_plan',arguments=dict(ask=encode_ask(interpretation()),patch=None,base_ref=None))]
            super().__init__(*args,**kwargs,transport=ScriptedTransport(steps),interactive_window=False)
    ports.Gateway=FixtureGateway
    def observe(value):
        with (out/'planner-observations.jsonl').open('a') as log:log.write(json.dumps(value)+'\n')
    async def entry(workspace,conversation,message,**kwargs):
        active['action']=message.get('action') is not None
        with (out/'planner-contexts.jsonl').open('a') as log:log.write(json.dumps(kwargs['context'])+'\n')
        async for event in run_turn(workspace,conversation,message,observation_sink=observe,**kwargs):yield event
    store=Store(os.environ['RAIL_API_DATABASE_URL'],os.environ['RAIL_AGENT_DATABASE_URL'],scope['workspace_id'],scope['user_id'])
    store.preflight()
    uvicorn.run(create_app(store,entry,origin='http://localhost:3502'),host='0.0.0.0',port=8000,access_log=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--out',required=True,type=Path)
    serve(parser.parse_args().out)
