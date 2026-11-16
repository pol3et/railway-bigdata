"""Scoped Docker acceptance. Requires an explicitly supplied verified runtime image."""
import argparse
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[3]
sys.path.insert(0,str(ROOT))
from infra.containers.environment import shared_container, inspect_container


def test_container(case):
    image=os.environ.get('RAIL_RUNTIME_IMAGE')
    if not image: raise ValueError('Supply RAIL_RUNTIME_IMAGE from the verified image manifest')
    shared=shared_container('rail-shared',55430,allow_legacy=True)
    network=next(iter(shared['networks']))
    address=shared['name'].lstrip('/')
    raw=Path(os.environ.get('RAIL_RAW_ROOT',Path.home()/'t9/<user>/data/RAILWAY/raw')).resolve()
    marker=Path(os.environ.get('RAIL_EXTERNAL_DRIVE_MARKER',Path.home()/'t9/README.md')).resolve()
    if not marker.is_file(): raise ValueError('T9 marker missing')
    command=['docker','run','--rm','--network',network,'--label','com.docker.compose.project=b-bootstrap',
        '--label','io.railway.repo=railway-bigdata','--label','io.railway.lifecycle=lane','--label','io.railway.lane=b-bootstrap',
        '--workdir','/app','--env',f'RAIL_TEST_DATABASE_URL=postgresql://postgres@{address}:5432/postgres',
        '--env','RAIL_TEST_LANE=b-bootstrap','--env','RAIL_BS_RAW_ROOT=/drive/raw','--env','RAIL_EXTERNAL_DRIVE_MARKER=/drive/README.md',
        '--env','PYTHONPATH=/app/src:/app:/test-deps','--env','PYTHONDONTWRITEBYTECODE=1',
        '--env','PYTEST_DISABLE_PLUGIN_AUTOLOAD=1']
    for path in ('src','tests','db','contracts','config','infra'):
        command += ['--mount',f'type=bind,src={ROOT/path},dst=/app/{path},readonly']
    command += ['--mount',f'type=bind,src={ROOT/"pyproject.toml"},dst=/app/pyproject.toml,readonly',
                '--mount',f'type=bind,src={raw},dst=/drive/raw,readonly',
                '--mount',f'type=bind,src={marker},dst=/drive/README.md,readonly']
    # Only pure-Python test dependencies; never mount a host venv over the image.
    for name in ('pytest','_pytest','pluggy','iniconfig','packaging','pygments'):
        path=Path(importlib.util.find_spec(name).origin).parent
        command += ['--mount',f'type=bind,src={path},dst=/test-deps/{name},readonly']
    py=Path(importlib.util.find_spec('py').origin)
    command += ['--mount',f'type=bind,src={py},dst=/test-deps/py.py,readonly']
    selected={
        'retained':['tests/engine/BS/test_retained.py'],
        'profiles':['tests/engine/BS/test_profiles.py','tests/engine/BS/test_qualification.py'],
        'failures':['tests/engine/BS','-k','not compose and not real_import and not selected_identity and not actual_chat and not cli_qualifies'],
        'portability':['tests/engine/BS/test_retained.py','-k','not real_import and not superuser'],
    }[case]
    command += [image,'python','-m','pytest','-q','-p','no:cacheprovider',*selected]
    subprocess.run(command,cwd=ROOT,check=True)
    print(json.dumps({'case':case,'passed':True,'model_calls':'synthetic HTTP only','shared_lifecycle_mutations':0}))


def main():
    p=argparse.ArgumentParser();p.add_argument('--case',required=True,choices=['retained','profiles','failures','portability','system'])
    p.add_argument('--live',action='store_true');p.add_argument('--profile',default='hosted',choices=['hosted','course'])
    p.add_argument('--project',default='b-bootstrap');p.add_argument('--postgres-port',default='55475');p.add_argument('--web-port',default='3475')
    p.add_argument('--out',type=Path,default=ROOT/'output/checkpoint/b-bootstrap')
    a=p.parse_args()
    if a.project!='b-bootstrap' or (a.postgres_port,a.web_port)!=('55475','3475'): raise ValueError('Harness only owns b-bootstrap on ports 55475/3475')
    if a.case!='system':
        if a.case=='portability': subprocess.run([sys.executable,'-m','pytest','-q','tests/engine/BS/test_startup.py'],cwd=ROOT,check=True)
        test_container(a.case);return
    env=dict(os.environ,RAIL_MODEL_PROFILE=a.profile if a.live else 'scripted',RAIL_POSTGRES_PORT=a.postgres_port,RAIL_WEB_PORT=a.web_port)
    if a.live:
        required=[f'RAIL_{a.profile.upper()}_ENV_FILE','RAIL_MODEL_BUDGET_SCOPE','RAIL_MODEL_SCOPE_CAP_MICRO_USD','RAIL_MODEL_RUN_CAP_MICRO_USD','RAIL_MODEL_RATE_CARD']
        if any(not env.get(k) for k in required): raise ValueError('Live system test requires owner file path, reviewed rate card and orchestrator caps; no calls made')
    subprocess.run([str(ROOT/'scripts/dev'),'--lane',a.project],env=env,cwd=ROOT,check=True)
    subprocess.run([sys.executable,str(ROOT/'tests/engine/BS/browser_smoke.py'),'--out',str(a.out)],env=env,cwd=ROOT,check=True)


def serve_stub():
    """Test-only course endpoint; never used by application composition."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args): pass
        def do_POST(self):
            payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            choice=payload.get('tool_choice',{}).get('function',{}).get('name')
            calls=[{'id':'stub-call','type':'function','function':{'name':choice,'arguments':'{"ok":true}'}}] if choice else []
            body=json.dumps({'choices':[{'message':{'content':None if calls else 'ok','tool_calls':calls}}],
                'usage':{'prompt_tokens':3,'completion_tokens':2,'prompt_tokens_details':{'cached_tokens':0,'cache_write_tokens':0}}}).encode()
            self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)))
            self.end_headers();self.wfile.write(body)
    ThreadingHTTPServer(('0.0.0.0',8099),Handler).serve_forever()


if __name__=='__main__':
    if sys.argv[1:]==['--serve-stub']: serve_stub()
    else: main()
