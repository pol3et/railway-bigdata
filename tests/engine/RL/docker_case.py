"""Real-data Docker rehearsal. Model scripting exists only in this test package."""
import asyncio
from datetime import UTC, datetime
import importlib.util
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
from uuid import uuid4

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from railway_engine.calculations.contracts import validator
from railway_engine.catalogue.reference import accept_reference
from railway_engine.db.serving import ServingStore
from railway_engine.storage import Storage

OUT=Path('/evidence')
QUESTION="Compare annual rail passenger-kilometres in Hungary and Austria from 2010 to 2014; show both series, the visual gap, and each country's change."
REFUSAL='Show the change in annual Eurostat rail passenger-kilometres in Hungary from 2010 to 2023, without substituting a national series.'


def admin():
    return psycopg.connect(os.environ['RAIL_MIGRATOR_DATABASE_URL'],autocommit=True)


def setup():
    from infra.containers.platform_ops import migrate
    migrate(Path('/app'),os.environ['RAIL_MIGRATOR_DATABASE_URL'])
    with admin() as db:
        roles={'lane_api':['rail_agent_writer','rail_result_reader','app_rw'],
            'lane_evidence':['rail_stats_reader','rail_catalog_reader','rail_record_reader','rail_result_reader','rail_result_writer','rail_step_runner'],
            'lane_workspace':['rail_widget_writer','rail_result_reader','rail_step_runner']}
        for name,members in roles.items():
            db.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT PASSWORD {}').format(sql.Identifier(name),sql.Literal(os.environ['RAIL_SMOKE_PASSWORD'])))
            db.execute(sql.SQL('GRANT CONNECT ON DATABASE postgres TO {}').format(sql.Identifier(name)))
            for member in members:
                db.execute(sql.SQL('GRANT {} TO {} WITH INHERIT TRUE').format(sql.Identifier(member),sql.Identifier(name)))
        db.execute(sql.SQL('ALTER ROLE acq_writer PASSWORD {}').format(sql.Literal(os.environ['RAIL_SMOKE_PASSWORD'])))
        # The only synthetic data here are the explicit zero-cost scripted model's rates.
        db.execute("""INSERT INTO ops.rate_card(provider_profile,model_id,version,input_micro_usd_per_million,
            cached_micro_usd_per_million,cache_write_micro_usd_per_million,output_micro_usd_per_million,source_note,valid_from)
            VALUES('hosted','scripted-test','b-xchain-scripted',0,0,0,0,'SYNTHETIC test transport; no provider call',now())""")
        from railway_engine.models.settings import rate_card_from_config
        rate=rate_card_from_config()
        keys=list(rate)
        db.execute(sql.SQL('INSERT INTO ops.rate_card({}) VALUES({})').format(
            sql.SQL(',').join(map(sql.Identifier,keys)),sql.SQL(',').join(sql.Placeholder() for _ in keys)),list(rate.values()))
    captures=json.loads(Path('/support/capture.json').read_text())
    for capture in captures['captures']:
        key=Storage.key(capture['sha256'])
        destination=Path(os.environ['RAIL_RAW_ROOT'])/key
        destination.parent.mkdir(parents=True,exist_ok=True)
        if not destination.exists(): shutil.copyfile(Path('/captures')/key,destination)
    runpy.run_path('/support/load_demo_data.py',run_name='__main__')
    loaded=json.loads((OUT/'loaded-data.json').read_text())
    with admin() as db:
        accepted=accept_reference(db,actor_id=loaded['actor_id'],workspace_id=loaded['workspace_id'],
            request_id=str(uuid4()),reason='Accept verified reference bindings for the b-xchain real-data Docker rehearsal')
        source=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
    loaded['model_source_id']=source
    (OUT/'loaded-data.json').write_text(json.dumps(loaded,indent=2)+'\n')
    print('Catalogue accepted; runtime roles are non-superuser; publisher data unchanged',flush=True)


def context():
    loaded=json.loads((OUT/'loaded-data.json').read_text())
    c=dict(workspace_id=loaded['workspace_id'],user_id=loaded['actor_id'],conversation_id=None,agent_run_id=None,
        task_id=None,turn_id=None,tool_call_id=None,idempotency_key=str(uuid4()),origin='chat',base_version=None,
        task=None,source_asof=None,system_asof=None)
    with psycopg.connect(os.environ['RAIL_API_DATABASE_URL'],autocommit=True) as db:
        c['conversation_id']=str(ServingStore(db).create_conversation(c,'b-xchain Docker comparison'))
    os.environ['RAIL_MODEL_SOURCE_ID']=loaded['model_source_id']
    return c


def scripted_qualification():
    from railway_engine.models.composition import scripted_profile, profile_identity, identity_sha256
    profile=scripted_profile()
    record=dict(schema_version=2,**profile_identity(profile),identity_sha256=identity_sha256(profile),
        qualified_at=datetime.now(UTC).isoformat(),outcomes=dict(tool_calling=True,named_tool_choice=True,
        forced_final=True,forced_route=True,usage_fields=True,input_token_upper_bound=262144,concurrency=1),
        measurements=[],limitation='SYNTHETIC transport; no real model call')
    os.environ['RAIL_MODEL_PROFILE']='scripted'
    (OUT/'scripted-qualification.json').write_text(json.dumps(record,indent=2)+'\n')
    os.environ.update(RAIL_MODEL_QUALIFICATION='/evidence/scripted-qualification.json',RAIL_HOSTED_MODEL='scripted-test')
    os.environ['RAIL_HOSTED_REASONING_EFFORT']=''


def invoke(case,c,*,client=None,output=None):
    if case not in ('live','live-refusal'):
        scripted_qualification()
        os.environ['RAIL_SMOKE_CASE']=case
    output=output or ('demo-turn.json' if case=='live' else 'demo-refusal.json' if case in ('refusal','live-refusal') else 'scripted-turn.json' if case=='scripted' else 'poisoned-turn.json')
    if (OUT/output).is_file():
        previous=json.loads((OUT/output).read_text())
        shutil.copyfile(OUT/output,OUT/(Path(output).stem+'-'+previous['run_id']+'.json'))
        (OUT/output).unlink()
    command=[sys.executable,'-m','railway_engine' if case in ('live','live-refusal') else 'tests.engine.RL.smoke_cli','runtime.loop','ask','--workspace-id',c['workspace_id'],
        '--conversation-id',c['conversation_id'],'--user-id',c['user_id'],'--client-request-id',client or str(uuid4()),
        '--question',REFUSAL if case in ('refusal','live-refusal') else QUESTION,'--output',str(OUT/output)]
    result=subprocess.run(command,env=os.environ.copy(),check=False,text=True,capture_output=True)
    print(result.stdout,flush=True)
    if result.returncode and not (OUT/output).is_file():
        print('CLI stderr:',result.stderr[-4000:],flush=True)
        raise RuntimeError('CLI failed')
    data=json.loads((OUT/output).read_text())
    for event in data['events']: validator('schema/stream.schema.json').validate(event)
    return data


def export(data,prefix):
    with admin() as db:
        with db.cursor(row_factory=dict_row) as cursor:
            calls=cursor.execute('SELECT role_label,model_id,status,input_tokens,cached_tokens,output_tokens,reasoning_tokens,usage_known,id,provider_request_id FROM ops.model_call WHERE agent_run_id=%s ORDER BY created_at',
                (data['run_id'],)).fetchall()
            tools=cursor.execute('SELECT seq,tool_name,args FROM conv.tool_call WHERE agent_run_id=%s ORDER BY seq',
                (data['run_id'],)).fetchall()
            spend=cursor.execute('SELECT kind,amount_micro_usd,model_call_id,id FROM ops.spend_entry WHERE agent_run_id=%s ORDER BY created_at',
                (data['run_id'],)).fetchall()
        ledger=dict(model_calls=calls,spend_entries=spend,tool_calls=tools,proof_mode='live provider' if prefix in ('demo','live-refusal','qualification') else 'scripted; no provider call')
        (OUT/(prefix+'-ledger.txt')).write_text(json.dumps(ledger,indent=2,default=str)+'\n')
        records=[]; charts=[]
        for event in data['events']:
            if event['type']=='data-widget':
                for source in event['data']['spec']['sources']:
                    result=db.execute('SELECT output,render_tables FROM serve.derived_result WHERE handle=%s',(source['handle'],)).fetchone()
                    charts.append(dict(widget_id=event['data']['widget_id'],version=event['data']['version'],source=source,
                        rows=result[0],lineage=result[1]['row_lineage'],captures=result[1]['captures'],
                        displayed_tables=event['data']['render_tables'],displayed_cells=event['data']['cells']))
            if event['type']=='data-answer':
                for claim in event['data']['claims']:
                    for ref in claim['value_refs']:
                        result=db.execute('SELECT output,render_tables FROM serve.derived_result WHERE handle=%s',(ref['handle'],)).fetchone()
                        row=next(r for r in result[0] if r['row_id']==ref['row_id'])
                        captures=result[1]['captures']
                        records.append(dict(claim=claim['text'],reference=ref,calculation=result[1]['calculation'],row=row,
                            captures=[c for c in captures if c['evidence_id'] in row['evidence_ids']]))
        (OUT/(prefix+'-evidence.txt')).write_text(json.dumps(dict(answer_claims=records,charts=charts),indent=2,default=str)+'\n')
    return ledger


def run_case(case):
    c=context()
    if case in ('scripted','refusal','live','live-refusal'):
        data=invoke(case,c)
        terminal=data['events'][-1]['data']
        export(data,'live-refusal' if case=='live-refusal' else 'refusal' if case=='refusal' else 'demo' if case=='live' else 'scripted')
        budget()
        expected='ENDPOINT_MISSING' if case in ('refusal','live-refusal') else 'answered'
        assert terminal['finish_reason']==expected,terminal
        assert any(e['type']=='data-widget' for e in data['events']) == (case not in ('refusal','live-refusal'))
        print(json.dumps(dict(case=case,ok=True,**terminal)),flush=True)
    elif case=='poison-cancel':
        data=invoke('poison',c)
        assert data['events'][-1]['data']['finish_reason']=='CHECK_FAILED'
        assert '999999' not in json.dumps(data)
        # Real private MCP cancellation/terminal fencing, against shared disposable tests.
        subprocess.run(['uv','pip','install','--python',sys.executable,'pytest==9.0.1'],check=True)
        result=subprocess.run([sys.executable,'-m','pytest','-q','tests/engine/TE/test_http.py','tests/engine/TW/test_live_guards.py'],check=True,text=True,capture_output=True)
        (OUT/'poisoned-answer.txt').write_text('Poisoned final rejected; no 999999 in stream.\n'+result.stdout)
        print(result.stdout,flush=True)
    elif case=='scope-replay':
        client=str(uuid4())
        first=invoke('scripted',c,client=client,output='replay-first.json')
        second=invoke('scripted',c,client=client,output='replay-second.json')
        assert second['replayed'] and first['events']==second['events']
        with admin() as db:
            assert db.execute('SELECT count(*) FROM conv.agent_run WHERE conversation_id=%s',(c['conversation_id'],)).fetchone()[0]==1
            handle=db.execute('SELECT handle FROM serve.derived_result WHERE agent_run_id=%s LIMIT 1',(first['run_id'],)).fetchone()[0]
            c['workspace_id']=str(db.execute("SELECT id FROM app.workspace WHERE slug='system'").fetchone()[0])
            try: ServingStore(db).read_result(c,handle)
            except psycopg.errors.InsufficientPrivilege: pass
            else: raise AssertionError('Cross-workspace read was permitted')
        print('Duplicate/replay uses one run and no additional model call; cross-workspace read denied',flush=True)
    else:
        raise RuntimeError('Live qualification has not run')


def budget():
    filename=os.environ.get('RAIL_LIVE_BUDGET_FILE')
    if not filename: return
    with admin() as db,db.cursor(row_factory=dict_row) as cursor:
        calls=cursor.execute("""SELECT a.request_id,a.params->>'reasoning_effort' AS reasoning_effort,
          a.params->'run_ref' AS run_ref,c.model_id,c.status,c.input_tokens,c.cached_tokens,c.output_tokens,c.reasoning_tokens,
          c.usage_known,(SELECT coalesce(sum(s.amount_micro_usd),0) FROM ops.spend_entry s
          WHERE coalesce(s.model_call_id,s.id)=a.request_id) AS charged_micro_usd,
          c.provider_request_id FROM ops.admin_action a LEFT JOIN ops.model_call c ON c.id=a.request_id
          WHERE a.action='model_attempt_started' AND a.params->>'budget_scope'='b-xchain-live' ORDER BY a.at""").fetchall()
    record=budget_record(calls)
    Path(filename).write_text(json.dumps(record,indent=2,default=str)+'\n')
    print(json.dumps({'live_ledger_calls':len(calls),'charged_micro_usd':record['charged_micro_usd'],'unresolved':record['unresolved']}),flush=True)


def budget_record(calls):
    rows=[row | {'charged_micro_usd':int(row['charged_micro_usd'])} for row in calls]
    return dict(charged_micro_usd=sum(row['charged_micro_usd'] for row in rows),
        unresolved=any(not row['usage_known'] for row in rows),calls=rows)


def qualification():
    qualification_file=OUT/'qualification/hosted.json'
    if qualification_file.is_file():
        record=json.loads(qualification_file.read_text())
        if (record.get('model_id')==os.environ.get('RAIL_HOSTED_MODEL')
            and record.get('reasoning_effort')==os.environ.get('RAIL_HOSTED_REASONING_EFFORT')
            and all(record.get('outcomes',{}).get(k) is True for k in ('tool_calling','named_tool_choice','forced_final','forced_route','usage_fields'))
            and record.get('measurements') and all(m.get('attempt_id') and (m.get('cost') or {}).get('settled') is not None for m in record['measurements'])):
            print('Reusing this attempt’s ledgered qualification evidence; no new qualification calls',flush=True)
            return
    from railway_engine.runtime.loop.host import admit
    c=context()
    with psycopg.connect(os.environ['RAIL_API_DATABASE_URL'],autocommit=True) as db:
        c,_,_=admit(db,c,'Qualify the hosted model for bounded function calls',str(uuid4()))
    command=[sys.executable,'-m','railway_engine','models','qualify','--live','--profiles','hosted',
        '--checks','named_tool_choice,forced_final,forced_route,usage_fields','--workspace-id',c['workspace_id'],
        '--agent-run-id',c['agent_run_id'],'--out','/evidence/qualification']
    result=subprocess.run(command,env=os.environ.copy(),capture_output=True,text=True)
    # Never dump provider/credential-bearing process state on failure.
    with psycopg.connect(os.environ['RAIL_API_DATABASE_URL'],autocommit=True) as db:
        ServingStore(db).finish_run(c,c['agent_run_id'],{'status':'completed' if result.returncode==0 else 'failed','terminal_reason':'model_qualification'})
    export({'run_id':c['agent_run_id'],'events':[]},'qualification')
    budget()
    if result.returncode:
        raise RuntimeError('Live model qualification failed; inspect sanitized qualification and ledger records')
    print('Live tool qualification completed through G',flush=True)


if __name__=='__main__':
    if sys.argv[1]=='setup': setup()
    elif sys.argv[1]=='qualify': qualification()
    elif sys.argv[1]=='budget': budget()
    elif sys.argv[1]=='checks':
        subprocess.run(['uv','pip','install','--python',sys.executable,'pytest==9.0.1'],check=True)
        for lane in ('TE','RR','RL'):
            subprocess.run(['./scripts/check',lane],check=True)
    else: run_case(sys.argv[1])
