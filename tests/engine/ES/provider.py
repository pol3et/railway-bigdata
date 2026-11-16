"""ES-only scripted model transport; API, gateway, MCP and database stay real."""
import json
import os
from pathlib import Path
import uvicorn
from railway_engine.models import Gateway
from railway_engine.runtime.loop import ports, run_turn
from railway_engine.api.stream.http import create_app
from railway_engine.api.stream.store import Store
from tests.engine.ES.fixtures import FINAL, rescale, annotation, query_args

class Transport:
    def __call__(self,profile,payload,**bounds):
        messages=payload.get('input',payload.get('messages',[]))
        selected=json.loads(next(m['content'] for m in messages if m.get('role')=='user'))
        history=[json.loads(m['output']) for m in messages if m.get('type')=='function_call_output']
        scenario=json.loads(Path('/lane/scenario.json').read_text())['scenario']
        wid=selected['selected']['widget_id']; n=len(history)
        append=[('stats_query',query_args(['EU27_2020']) | dict(period_to=selected['edit_scope']['period_to'])),('step_append',dict(widget_id=wid,handle=None,position='auto',show=True))]
        index=('step_rescale',rescale(wid,base_period='2011' if scenario=='wrong' else '2010'))
        status=('widget_annotate',annotation(wid,kind='status_callout',status='estimated'))
        if selected.get('choice')=='published_eu': calls=append
        elif scenario=='wrong': calls=[index]
        elif scenario=='omit': calls=[index]
        elif scenario=='choice': calls=[index,status]
        else: calls=[index,status]+append
        name,args=calls[n] if n<len(calls) else ('final_answer',FINAL)
        args=dict(args)
        if name=='step_append': args['handle']=next(r['result']['handle'] for r in history if r['result'].get('kind')=='stats_query')
        return dict(tool_call=dict(name=name,arguments=args,call_id='es-'+str(n)),output=None,
            usage=dict(input=1,output=1,cached=0,cache_write=0,reasoning=0),provider_request_id='synthetic-es',ttft=None)

class TestGateway(Gateway):
    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs,transport=Transport())

def main():
    seed=json.loads(Path('/lane/seed.json').read_text())
    os.environ.update(RAIL_DEMO_WORKSPACE_ID=seed['workspace_id'],RAIL_DEMO_USER_ID=seed['user_id'],RAIL_MODEL_SOURCE_ID=seed['model_source_id'])
    ports.Gateway=TestGateway
    store=Store(*(os.environ[k] for k in ('RAIL_API_DATABASE_URL','RAIL_AGENT_DATABASE_URL','RAIL_DEMO_WORKSPACE_ID','RAIL_DEMO_USER_ID')))
    store.preflight()
    uvicorn.run(create_app(store,run_turn),host='0.0.0.0',port=8000,access_log=False)

if __name__=='__main__': main()
