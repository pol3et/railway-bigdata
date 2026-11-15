"""Local stream service CLI."""
import argparse
import os
import httpx
import uvicorn
from .http import create_app
from .store import Store

def main(argv=None):
    p=argparse.ArgumentParser();p.add_argument('command',choices=['serve','health']);p.add_argument('--host',default='127.0.0.1');p.add_argument('--port',type=int,default=8000);a=p.parse_args(argv)
    if a.command=='health':
        try: return 0 if httpx.get(f'http://127.0.0.1:{a.port}/health',timeout=3,trust_env=False).is_success else 1
        except httpx.HTTPError: return 1
    names=['RAIL_API_DATABASE_URL','RAIL_AGENT_DATABASE_URL','RAIL_DEMO_WORKSPACE_ID','RAIL_DEMO_USER_ID']
    if any(not os.environ.get(n) for n in names+['RAIL_EVIDENCE_DATABASE_URL','RAIL_WORKSPACE_DATABASE_URL']): print('Missing stream environment configuration');return 78
    store=Store(*(os.environ[n] for n in names));store.preflight()
    uvicorn.run(create_app(store),host=a.host,port=a.port,access_log=False)
    return 0
