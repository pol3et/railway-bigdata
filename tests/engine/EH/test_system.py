"""D6: isolated Docker, retained publisher data, real gateway/runtime/SQL/MCP.
Only the outbound model transport is scripted. No quality baseline or human pilot.
"""
import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import UTC,datetime
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from uuid import uuid4

ROOT=Path(__file__).resolve().parents[3]
OUT=Path('/evidence')


def setup():
    import psycopg
    from psycopg import sql
    from infra.containers.platform_ops import migrate
    from railway_engine.storage import Storage
    from railway_engine.catalogue.reference import accept_reference
    migrate(ROOT,os.environ['RAIL_MIGRATOR_DATABASE_URL'])
    with psycopg.connect(os.environ['RAIL_MIGRATOR_DATABASE_URL'],autocommit=True) as db:
        for role,members in {'eval_api':['rail_agent_writer','rail_result_reader','app_rw'],
            'eval_evidence':['rail_stats_reader','rail_catalog_reader','rail_record_reader','rail_result_reader','rail_result_writer','rail_step_runner'],
            'eval_workspace':['rail_widget_writer','rail_result_reader','rail_step_runner']}.items():
            db.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT').format(sql.Identifier(role)))
            for member in members:db.execute(sql.SQL('GRANT {} TO {}').format(sql.Identifier(member),sql.Identifier(role)))
        db.execute("INSERT INTO ops.rate_card(provider_profile,model_id,version,input_micro_usd_per_million,cached_micro_usd_per_million,cache_write_micro_usd_per_million,output_micro_usd_per_million,source_note,valid_from) VALUES('hosted','scripted-test','eval-close-scripted',0,0,0,0,'SYNTHETIC transport; no provider calls',now())")
    captures=json.loads(Path('/support/capture.json').read_text())
    for capture in captures['captures']:
        key=Storage.key(capture['sha256']);dest=Path(os.environ['RAIL_RAW_ROOT'])/key
        dest.parent.mkdir(parents=True,exist_ok=True)
        if not dest.exists():shutil.copyfile(Path('/captures')/key,dest)
    runpy.run_path('/support/load_demo_data.py',run_name='__main__')
    loaded=json.loads((OUT/'loaded-data.json').read_text())
    with psycopg.connect(os.environ['RAIL_MIGRATOR_DATABASE_URL']) as db:
        accept_reference(db,actor_id=loaded['actor_id'],workspace_id=loaded['workspace_id'],request_id=str(uuid4()),reason='Evaluation system test against retained publisher captures')
        loaded['model_source_id']=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
    (OUT/'loaded-data.json').write_text(json.dumps(loaded,indent=2)+'\n')
    from railway_engine.models.composition import scripted_profile,profile_identity,identity_sha256
    profile=scripted_profile()
    record=dict(profile_identity(profile),schema_version=2,identity_sha256=identity_sha256(profile),
        qualified_at=datetime.now(UTC).isoformat(),outcomes=dict(tool_calling=True,named_tool_choice=True,input_token_upper_bound=262144,concurrency=1),
        measurements=[],limitation='SYNTHETIC system-test transport only')
    (OUT/'scripted-qualification.json').write_text(json.dumps(record)+'\n')


def cases():
    import psycopg
    from psycopg.types.json import Jsonb
    from railway_engine.evaluation.checkpoint.corpus import build_drafts,empty_state,export_bundle
    from railway_engine.evaluation.checkpoint.intake import import_truth
    from railway_engine.labelling.golden import make_return
    from railway_engine.evaluation.checkpoint.runtime_adapter import EngineStore,run_turn,seal_database
    from railway_engine.evaluation.checkpoint.runner import run_suite,replay,atomic,recover
    from railway_engine.review import digest
    from railway_engine.runtime.loop import ports
    from tests.engine.RL.smoke_cli import ScriptedGateway
    loaded=json.loads((OUT/'loaded-data.json').read_text());os.environ['RAIL_MODEL_SOURCE_ID']=loaded['model_source_id']
    # Test-only labels are explicitly synthetic. They cannot be reported as real human gold.
    with psycopg.connect(os.environ['RAIL_MIGRATOR_DATABASE_URL']) as db:
        ids=[str(r[0]) for r in db.execute("SELECT o.record_id FROM stats.observations_at(NULL,statement_timestamp(),statement_timestamp()) o JOIN stats.series s ON s.id=o.series_id WHERE o.period_key BETWEEN '2010' AND '2023' AND s.dimensions->>'geo' IN ('HU','AT')").fetchall()]
        corpus=db.execute('SELECT eval.snapshot(%s::uuid[])',(ids,)).fetchone()[0]
        state=empty_state();first=next(e for e in corpus['entries'] if json.loads(e['content']).get('value_num') is not None)
        owner=loaded['actor_id'];reviewer=str(db.execute("SELECT id FROM app.user_account WHERE platform_role='reviewer' LIMIT 1").fetchone()[0]);workspace=loaded['workspace_id']
        for value in (corpus,state):
            sha=digest(value);db.execute("INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,durability,source_id,retention_class) VALUES(%s,0,'application/json',%s,'trace_log','unique_derived',%s,'unique_derived') ON CONFLICT DO NOTHING",(sha,f'sha256/{sha[:2]}/{sha[2:4]}/{sha}',loaded['model_source_id']))
        selections=[dict(case_id='synthetic-system-'+kind,category='statistics_lookup',record_ids=[first['record_id']],question=question,language='en',set_role='development',evidence_family='synthetic-system-verification') for kind,question in (
            ('normal','Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014'),
            ('refusal','Show the change in annual Eurostat rail passenger-kilometres in Hungary from 2010 to 2023 without substitution'))]
        drafts,_=build_drafts(corpus,state,selections)
        bundle=export_bundle(db,selection=dict(corpus=corpus,start_state=state,cases=drafts,actor_id=owner,workspace_id=workspace),assignee=reviewer)
        truths={}
        source=json.loads(first['content'])
        for item in bundle['review_bundle']['items']:
            t=deepcopy(item['payload']['data']);t.update(schema_version='railway-golden-case-v2',answerable=True,semantic_rubric='Synthetic test only; human interpretation remains pending',targets=[dict(id='source-value',kind='decimal',subject_id=source['series_id'],measure_id='rail.passenger_km',period=source['period_key'],unit='MIO_PKM',value=source['value_num'],tolerance='0')],required_evidence=[],acceptable_evidence=[],expected_effects=dict(allow_extra=False,changes=[]))
            truths[item['item_id']]=t
        returned=make_return(bundle,truths);import_truth(db,returned,actor_id=reviewer,workspace_id=workspace)
        saved=[db.execute('SELECT payload FROM eval.case_pool WHERE case_id=%s',(d['case_id'],)).fetchone()[0] for d in drafts]
        seal_database(db)
    suite=dict(experiment_id='synthetic-system-'+uuid4().hex,cases=saved,corpus=corpus,start_state=state,arms=[dict(id='engine',model='scripted-test',config={'live':False})],repeats=2)
    ports.Gateway=ScriptedGateway
    @asynccontextmanager
    async def factory(arm,identity,context):
        os.environ['RAIL_SMOKE_CASE']='refusal' if identity['case_id'].endswith('refusal') else 'scripted'
        yield run_turn
    with psycopg.connect(os.environ['RAIL_EVAL_API_DATABASE_URL'],autocommit=True) as api,psycopg.connect(os.environ['RAIL_EVAL_DATABASE_URL'],autocommit=True) as ev,psycopg.connect(os.environ['RAIL_EVAL_EVIDENCE_DATABASE_URL'],autocommit=True) as evidence:
        store=EngineStore(OUT/'runs',api_db=api,eval_db=ev,evidence_db=evidence,actor_id=owner,workspace_id=workspace)
        result=asyncio.run(run_suite(suite,arm_factory=factory,store=store))
        atomic(OUT/'outcomes-summary.json',[{k:r.get(k) for k in ('case_id','outcome','reason','fresh','attempt_ids')} for r in result['outcomes']])
        assert len(result['outcomes'])==4
        assert all(r['outcome']=='completed' for r in result['outcomes']), [(r['outcome'],r['reason']) for r in result['outcomes']]
        attempts=[a for r in result['outcomes'] for a in r['attempt_ids']]
        assert len(attempts)==len(set(attempts)) and all(r['fresh'] for r in result['outcomes'])
        assert all(r['symbolic_effects'] for r in result['outcomes'] if r['case_id'].endswith('normal'))
        assert all(not r['symbolic_effects'] for r in result['outcomes'] if r['case_id'].endswith('refusal'))
        # Duplicate experiment never sends another call, including after interruption.
        duplicate=EngineStore(OUT/'duplicates',api_db=api,eval_db=ev,evidence_db=evidence,actor_id=owner,workspace_id=workspace)
        again=asyncio.run(run_suite(suite,arm_factory=factory,store=duplicate))
        assert all(r['outcome']=='failed' and not r['attempt_ids'] for r in again['outcomes'])
        import socket
        original=socket.socket
        def denied(*args,**kwargs):raise AssertionError('replay attempted network')
        socket.socket=denied
        try:
            report=replay(store.directory);assert report==replay(store.directory)
        finally:socket.socket=original
        assert report['scheduled']==4
        cancelled=deepcopy(suite);cancelled['experiment_id']+='-cancel'
        async def stopped(*args,**kwargs):
            raise asyncio.CancelledError()
            yield
        stopstore=EngineStore(OUT/'cancelled',api_db=api,eval_db=ev,evidence_db=evidence,actor_id=owner,workspace_id=workspace)
        try:asyncio.run(run_suite(cancelled,runtime=stopped,store=stopstore))
        except asyncio.CancelledError:pass
        else:raise AssertionError('cancellation did not propagate')
        assert all(r['outcome']=='cancelled' for r in recover(stopstore.directory))
        summary=dict(scheduled=4,fresh_attempts=len(attempts),normal_and_missing_endpoint=True,duplicate_no_dispatch=True,replay_network_blocked=True,cancellation_retained=True,counts=loaded['counts'],quality_baseline=False,hosted_spend_micro_usd=0)
        atomic(OUT/'system-summary.json',summary);print(json.dumps(summary),flush=True)


if __name__=='__main__':
    {'setup':setup,'cases':cases}[sys.argv[1]]()
else:
    import pytest
    @pytest.mark.skipif(os.environ.get('RAIL_EVAL_SYSTEM')!='1',reason='explicit Docker system opt-in required')
    def test_scripted_full_stack():
        root=Path.home();marker=root/'t9/README.md';assert marker.is_file(),'T9 required; no Mac fallback'
        packet=root/'work/railway-bigdata/.ship/orchestration/railway-design'
        out=ROOT/'output/checkpoint/eval-close/system';out.mkdir(parents=True,exist_ok=True)
        data=root/'t9/<user>/data/RAILWAY/b-eval-close';(data/'raw').mkdir(parents=True,exist_ok=True)
        env={k:v for k,v in os.environ.items() if not any(x in k for x in ('API_KEY','TOKEN','SECRET','PASSWORD','HOSTED_ENV_FILE'))}
        env.update(RAIL_EVAL_ROOT=str(ROOT),RAIL_EVAL_OUT=str(out),RAIL_EVAL_DATA=str(data.resolve()),RAIL_EVAL_CAPTURES=str((root/'t9/<user>/data/RAILWAY/raw').resolve()),RAIL_EVAL_LOADER=str(packet/'lanes/i-w4/a1/load_demo_data.py'),RAIL_EVAL_MANIFEST=str(packet/'lanes/i-w2/a1/live-capture.json'),RAIL_EVAL_T9_MARKER=str(marker.resolve()))
        compose=['docker','compose','--env-file','/dev/null','-f',str(Path(__file__).with_name('compose.eval.yaml')),'-p','b-eval-close']
        def run(args):
            result=subprocess.run(compose+args,env=env,capture_output=True,text=True,timeout=180)
            with (out/'docker.txt').open('a') as log:log.write(result.stdout+result.stderr)
            if result.returncode:
                logs=subprocess.run(compose+['logs','--no-color','--tail','60'],env=env,capture_output=True,text=True)
                with (out/'docker.txt').open('a') as log:log.write(logs.stdout+logs.stderr)
            assert result.returncode==0,(result.stdout+result.stderr)[-5000:]
        try:
            run(['up','-d','--wait','database'])
            run(['run','--rm','runner','python','tests/engine/EH/test_system.py','setup'])
            loaded=json.loads((out/'loaded-data.json').read_text())
            env.update(RAIL_DEMO_USER_ID=loaded['actor_id'],RAIL_DEMO_WORKSPACE_ID=loaded['workspace_id'])
            run(['up','-d','--wait','rail-evidence','rail-workspace','api','web'])
            run(['run','--rm','runner','python','tests/engine/EH/test_system.py','cases'])
            summary=json.loads((out/'system-summary.json').read_text())
            assert summary['fresh_attempts']>0 and not summary['quality_baseline']
        finally:run(['down','--volumes','--remove-orphans'])
