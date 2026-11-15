"""Recreate only this lane's API to exercise interruption boundaries."""
import json
import os
from pathlib import Path
import subprocess
import psycopg
from railway_engine.api.stream.bootstrap import local_environment,host_url
ROOT=Path(__file__).resolve().parents[3]
if __name__=='__main__':
    env=local_environment(dict(os.environ))
    if env.get('COMPOSE_PROJECT_NAME')!='b-xweb': raise ValueError('Only b-xweb is owned')
    env.setdefault('RAIL_POSTGRES_PORT','55457');env.setdefault('RAIL_WEB_PORT','3457')
    env.update(RAIL_RUNTIME='engine',RAIL_RUNTIME_IMAGE='eng-int-runtime:local',RAIL_PUBLIC_ORIGIN='http://localhost:3457',
        RAIL_RAW_ROOT=str(Path.home()/'t9/<user>/data/RAILWAY/raw'),RAIL_OUTPUT_ROOT=str(ROOT/'output'))
    loaded=json.loads((ROOT/'output/checkpoint/stream/demo-data.json').read_text())
    env.update(RAIL_DEMO_WORKSPACE_ID=loaded['workspace_id'],RAIL_DEMO_USER_ID=loaded['actor_id'])
    with psycopg.connect(host_url(env['RAIL_MIGRATOR_DATABASE_URL'],env['RAIL_POSTGRES_PORT'])) as db:
        env['RAIL_MODEL_SOURCE_ID']=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
    env.update(RAIL_HOSTED_MODEL='scripted-test',RAIL_MODEL_QUALIFICATION='/rail/output/checkpoint/stream/scripted-qualification.json',
        RAIL_STREAM_ENTRY='tests/engine/ST/test_server.py',RAIL_STREAM_MODULE='serve')
    subprocess.run(['docker','compose','--env-file','/dev/null','-p','b-xweb','-f',str(ROOT/'compose.yaml'),'-f',str(ROOT/'src/railway_engine/api/stream/compose.scripted.yaml'),
        'up','-d','--no-deps','--no-build','--force-recreate','--wait','api'],env=env,check=True)
