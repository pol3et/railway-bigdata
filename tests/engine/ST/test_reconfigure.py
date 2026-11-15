"""Recreate only this lane's API to exercise interruption boundaries."""
import json
import os
from pathlib import Path
import subprocess
import psycopg
from railway_engine.api.stream.bootstrap import local_environment,host_url,model_environment
ROOT=Path(__file__).resolve().parents[3]
if __name__=='__main__':
    env=model_environment(local_environment(dict(os.environ)),ROOT)
    ports={'b-xweb':('55457','3457'),'rail-b-truth-tf':('55467','3467')}
    project=env.get('COMPOSE_PROJECT_NAME')
    if project not in ports: raise ValueError('Only assigned browser-test projects are owned')
    postgres_port,web_port=ports[project]
    env.setdefault('RAIL_POSTGRES_PORT',postgres_port);env.setdefault('RAIL_WEB_PORT',web_port)
    if (env['RAIL_POSTGRES_PORT'],env['RAIL_WEB_PORT'])!=(postgres_port,web_port): raise ValueError('Project ports differ from its reservation')
    env.setdefault('RAIL_RUNTIME','engine');env.setdefault('RAIL_RUNTIME_IMAGE','eng-int-runtime:local')
    env.setdefault('RAIL_PUBLIC_ORIGIN','http://localhost:'+web_port)
    env.setdefault('RAIL_RAW_ROOT',str(Path.home()/'t9/<user>/data/RAILWAY/raw'))
    env.setdefault('RAIL_OUTPUT_ROOT',str(ROOT/'output'))
    loaded=json.loads((Path(env['RAIL_OUTPUT_ROOT'])/'checkpoint/stream/demo-data.json').read_text())
    env.update(RAIL_DEMO_WORKSPACE_ID=loaded['workspace_id'],RAIL_DEMO_USER_ID=loaded['actor_id'])
    with psycopg.connect(host_url(env['RAIL_MIGRATOR_DATABASE_URL'],env['RAIL_POSTGRES_PORT'])) as db:
        env['RAIL_MODEL_SOURCE_ID']=str(db.execute("SELECT id FROM raw.source WHERE source_key='system-storage'").fetchone()[0])
    subprocess.run(['docker','compose','--env-file','/dev/null','-p',project,'-f',str(ROOT/'compose.yaml'),'-f',str(ROOT/'src/railway_engine/api/stream/compose.scripted.yaml'),
        'up','-d','--no-deps','--no-build','--force-recreate','--wait','api'],env=env,check=True)
