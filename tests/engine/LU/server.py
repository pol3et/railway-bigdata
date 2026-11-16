"""Scripted provider only; production host, gateway, HTTP tools and store."""
import contextvars
import json
import os
import uvicorn
from railway_engine.models import Gateway
from railway_engine.runtime.loop import ports, run_turn
from railway_engine.api.stream.http import create_app
from railway_engine.api.stream.store import Store
from .fixtures import ScriptedLookup

scenario = contextvars.ContextVar('lookup-scenario')


class Transport:
    def __init__(self):
        self.model = ScriptedLookup(**scenario.get())

    def __call__(self, profile, payload, **bounds):
        messages = [dict(role='tool', content=i['output']) for i in payload['input'] if i.get('type')=='function_call_output']
        reply = self.model.complete('analyst', messages)
        return reply | dict(output=None,usage=None if self.model.failure=='usage' else dict(input=1,output=1,cached=0,cache_write=0,reasoning=0),provider_request_id='scripted-lookup',ttft=None)


class ScriptedGateway(Gateway):
    def __init__(self,*args,**kwargs):
        kwargs['transport']=Transport()
        super().__init__(*args,**kwargs)


def main():
    import re
    import logging
    # Diagnostic only: preserve lifecycle outcomes while recording a failed heartbeat.
    from railway_engine.models.bounded_io import BoundedIO
    original_call=BoundedIO.call
    def traced_call(self,operation,payload):
        try:
            result=original_call(self,operation,payload)
        except Exception as exc:
            if operation=='heartbeat':
                logging.getLogger(__name__).warning('Heartbeat error: %s %s',type(exc).__name__,getattr(exc,'sqlstate',None))
            raise
        if operation=='heartbeat' and not result:
            logging.getLogger(__name__).warning('Heartbeat refused')
        return result
    BoundedIO.call=traced_call
    ports.Gateway=ScriptedGateway
    async def run(*args,**kwargs):
        question=args[2]['message']['text']
        period=re.search(r'\b\d{4}(?:-Q[1-4])?\b',question).group()
        geo='HU' if 'HU' in question or 'Hungary' in question else 'AT'
        failure=next((name for cue,name in [('provider-error','provider'),('unknown-usage','usage'),('scope-attack','scope'),('stale-binding','binding'),('malformed-output','malformed')] if cue in question),None)
        token=scenario.set(dict(geo=geo,period=period,failure=failure))
        # Scenario selectors are test harness metadata, removed before trusted parsing.
        cleaned=dict(args[2],message=dict(args[2]['message'],text=question.split(' [')[0]))
        try:
            async for event in run_turn(args[0],args[1],cleaned,**kwargs):yield event
        finally:scenario.reset(token)
    store=Store(*(os.environ[k] for k in ('RAIL_API_DATABASE_URL','RAIL_AGENT_DATABASE_URL','RAIL_DEMO_WORKSPACE_ID','RAIL_DEMO_USER_ID')))
    store.preflight()
    uvicorn.run(create_app(store,run),host='0.0.0.0',port=8000,access_log=False)


if __name__=='__main__':main()
