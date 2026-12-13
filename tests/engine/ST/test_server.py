"""D4 engine entry: reuse RL's smoke provider; never fabricate publisher data."""
import contextvars
import os
import sys
import uvicorn
from railway_engine.models import Gateway
from railway_engine.runtime.loop import ports
from railway_engine.api.stream.runtime_adapter import select_runtime
from railway_engine.api.stream.http import create_app
from railway_engine.api.stream.store import Store
from tests.engine.RL.smoke_cli import ScriptedTransport

scenario=contextvars.ContextVar('scenario',default='scripted')
class SmokeGateway(Gateway):
    def __init__(self,*args,**kwargs):
        transport = ScriptedTransport
        if os.environ.get('RAIL_SCRIPTED_APPROVAL_SCENARIO') == '1':
            from tests.engine.PA.scripted import ApprovalTransport
            transport = ApprovalTransport
        kwargs['transport']=transport(scenario.get())
        super().__init__(*args,**kwargs)
def main():
    ports.Gateway=SmokeGateway
    engine=select_runtime(os.environ.get('RAIL_RUNTIME','engine'))
    async def run(*args,**kwargs):
        question=args[2]['message']['text']
        token=scenario.set('refusal' if '2023' in question else 'scripted')
        try:
            async for event in engine(*args,**kwargs):yield event
        finally:scenario.reset(token)
    store=Store(*(os.environ[k] for k in ['RAIL_API_DATABASE_URL','RAIL_AGENT_DATABASE_URL','RAIL_DEMO_WORKSPACE_ID','RAIL_DEMO_USER_ID']))
    store.preflight()
    uvicorn.run(create_app(store,run),host='0.0.0.0',port=8000,access_log=False)

if __name__=='__main__':main()
