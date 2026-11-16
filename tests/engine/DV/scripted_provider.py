"""Transport-only document smoke; quotations come exclusively from real tools."""
import json
import os
import re
import time
import uvicorn
from railway_engine.models import Gateway
from railway_engine.runtime.loop import ports
from railway_engine.api.stream.http import create_app
from railway_engine.api.stream.store import Store
from railway_engine.api.stream.runtime_adapter import select_runtime


class DocumentTransport:
    def __call__(self,profile,payload,**bounds):
        history=[json.loads(i['output']) for i in payload['input'] if i.get('type')=='function_call_output']
        n=len(history)
        if not history:
            text=json.dumps(payload,ensure_ascii=False)
            selected=re.search(r'Trusted selected report ID: ([0-9a-f-]{36})',text)
            if not selected:raise ValueError('Missing trusted report')
            name='docs_search';args=dict(query='Kostensteigerungen',document_id=selected[1],project_id=None,language=None,
                doc_type=None,date_from=None,date_to=None,limit=8,cursor=None,as_of=None)
        elif n==1:
            hits=history[0]['result']['data']['hits']
            hit=next((h for h in hits if 'Kostensteigerung' in h['snippet']),hits[0])
            name='docs_read';args=dict(passage_id=hit['passage_id'],document_id=None,page=None,offset=0,max_chars=1500)
        elif n==2:
            name='render_widget';args=dict(handle=history[1]['result']['handle'],preset='table',title=None)
        else:
            w=history[1]['result']['data'];v=history[2]['result']['data']
            name='final_answer';args=dict(status='completed',reason=None,answer_type='passage',claims=[dict(id='c1',text='{q1}',relation='quoted',
                evidence_ids=[w['evidence_id']],value_refs=[],quote_refs=[dict(ref='q1',passage_id=w['passage_id'],start=w['start'],end=w['end'])],
                corroborated_by=[],independence=None)],verdicts=[],coverage=[],widget_refs=[dict(widget_id=v['widget_id'],version=v['version'])],limitations=[],question=None,next_actions=[])
        time.sleep(float(os.environ.get('RAIL_DOCS_SCRIPT_DELAY','0')))
        return dict(tool_call=dict(name=name,arguments=args,call_id='docs-script-'+str(n)),output=None,
            usage=dict(input=1,output=1,cached=0,cache_write=0,reasoning=0),provider_request_id='scripted-test',ttft=None)


class SmokeGateway(Gateway):
    def __init__(self,*args,**kwargs):
        kwargs['transport']=DocumentTransport()
        super().__init__(*args,**kwargs)


def main():
    ports.Gateway=SmokeGateway
    store=Store(*(os.environ[k] for k in ('RAIL_API_DATABASE_URL','RAIL_AGENT_DATABASE_URL','RAIL_DEMO_WORKSPACE_ID','RAIL_DEMO_USER_ID')))
    store.preflight()
    uvicorn.run(create_app(store,select_runtime('engine')),host='0.0.0.0',port=8000,access_log=False)


if __name__=='__main__':main()
