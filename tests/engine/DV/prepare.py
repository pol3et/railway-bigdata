"""Lane-only local role setup and real retained load, with no credential files."""
import json
import os
from pathlib import Path
import threading
import time
import psycopg
from psycopg import sql
from railway_engine.documents.load.service import load
from railway_engine.storage import Storage
from railway_engine.models.composition import scripted_profile,profile_identity,identity_sha256
from datetime import UTC,datetime


def main():
    with psycopg.connect(os.environ['RAIL_MIGRATOR_DATABASE_URL'],autocommit=True) as db:
        roles={'lane_api':['app_rw','rail_result_reader','rail_agent_writer'],'lane_agent':['rail_agent_writer','rail_result_reader'],
            'lane_evidence':['rail_stats_reader','rail_catalog_reader','rail_record_reader','rail_document_reader','rail_result_reader','rail_result_writer','rail_step_runner'],
            'lane_workspace':['rail_widget_writer','rail_result_reader','rail_step_runner']}
        for name,members in roles.items():
            if not db.execute('SELECT 1 FROM pg_roles WHERE rolname=%s',(name,)).fetchone():
                db.execute(sql.SQL('CREATE ROLE {} LOGIN INHERIT').format(sql.Identifier(name)))
            for member in members:db.execute(sql.SQL('GRANT {} TO {} WITH INHERIT TRUE').format(sql.Identifier(member),sql.Identifier(name)))
        workspace=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0])
        user=str(db.execute("SELECT id FROM app.user_account WHERE display_name='Project owner'").fetchone()[0])
        source=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
        if not db.execute("SELECT 1 FROM ops.rate_card WHERE model_id='scripted-test'").fetchone():
            db.execute("""INSERT INTO ops.rate_card(provider_profile,model_id,version,input_micro_usd_per_million,cached_micro_usd_per_million,cache_write_micro_usd_per_million,output_micro_usd_per_million,source_note,valid_from)
                VALUES('hosted','scripted-test','document-transport/1',0,0,0,0,'Synthetic transport; no answering qualification',now())""")
        cfg=json.loads(Path('/data/load-config.json').read_text())
        result=load(cfg,connection=db,storage=Storage(cfg['raw_root'],db),cancel=threading.Event(),deadline=time.monotonic()+900)
        Path('/evidence/loaded.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    profile=scripted_profile();q=dict(schema_version=2,**profile_identity(profile),identity_sha256=identity_sha256(profile),qualified_at=datetime.now(UTC).isoformat(),
        outcomes=dict(tool_calling=True,named_tool_choice=True,forced_final=True,forced_route=True,usage_fields=True,input_token_upper_bound=262144,concurrency=1),
        measurements=[],limitation='SYNTHETIC document transport only; no real model call')
    Path('/data/scripted-qualification.json').write_text(json.dumps(q)+'\n')
    Path('/evidence/system-scope.json').write_text(json.dumps(dict(workspace_id=workspace,user_id=user,source_id=source))+'\n')
    print(json.dumps(dict(documents=len(result['items']),pages=[i['page_count'] for i in result['items']],published=[i['published'] for i in result['items']])))


if __name__=='__main__':main()
