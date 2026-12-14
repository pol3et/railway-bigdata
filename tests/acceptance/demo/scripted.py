"""Fixed QA provider scenarios; no question classification or publisher values.

An exact question selects a declared document fixture. Chart selections use the
existing approval transport. All other behavior is the quickstart smoke model.
"""
import json
import os
from pathlib import Path

from railway_engine.bootstrap.smoke import Transport as SmokeTransport, reply
from tests.engine.PA.scripted import ApprovalTransport


class Transport(SmokeTransport):
    def __init__(self, scenario):
        super().__init__(scenario)
        self.approval=ApprovalTransport('scripted')

    def __call__(self, profile, payload, **bounds):
        user=next((m.get('content','') for m in payload['input'] if m.get('role')=='user'),'')
        try:data=json.loads(user)
        except (ValueError,TypeError):data={}
        choice=payload.get('tool_choice')
        if (choice=={'type':'function','name':'route_decision'} and data.get('selection') and data['selection'][0].get('kind')=='widget'
            or choice=={'type':'function','name':'plan_edit'}
            or data.get('selected') and any(t.get('name')=='step_rescale' for t in payload.get('tools',[]))):
            return self.approval(profile,payload,**bounds)
        if self.scenario=='documents' and choice not in ({'type':'function','name':'route_decision'},{'type':'function','name':'summary_draft'}):
            cases=json.loads(Path(os.environ.get('RAIL_QA_CASES',Path(__file__).with_name('scripted_documents.json'))).read_text())
            case=next(c for c in cases if any(m.get('role')=='user' and m.get('content')==c['question'] for m in payload['input']))
            history=[json.loads(i['output']) for i in payload['input'] if i.get('type')=='function_call_output']
            if not history:
                return reply('docs_search',dict(query=case['query'],document_id=case['document_id'],project_id=None,
                    language=None,doc_type=None,date_from=None,date_to=None,limit=8,cursor=None,as_of=None))
            if len(history)==1:
                hits=history[0]['result']['data']['hits']
                fragment=' '.join(case['expected'].get('quote_contains','').split()).casefold()
                hit=next(h for h in hits if h['page']==case['expected']['page'] and h['document_id']==case['expected']['document_id']
                    and fragment in ' '.join(h.get('snippet','').split()).casefold())
                return reply('docs_read',dict(passage_id=hit['passage_id'],document_id=None,page=None,offset=0,max_chars=1500))
        return super().__call__(profile,payload,**bounds)


def main():
    if os.environ.get('RAIL_MODEL_PROFILE')!='scripted':raise SystemExit('QA transport requires scripted')
    from railway_engine.models import Gateway
    from railway_engine.runtime.loop import ports
    from railway_engine.api.stream.cli import main as serve
    class ScriptedGateway(Gateway):
        def __init__(self,*args,**kwargs):
            kwargs['transport']=Transport(os.environ.get('RAIL_SCRIPTED_SCENARIO','statistics'))
            super().__init__(*args,**kwargs)
    ports.Gateway=ScriptedGateway
    serve(['serve','--host','0.0.0.0','--port','8000'])


if __name__=='__main__':main()
