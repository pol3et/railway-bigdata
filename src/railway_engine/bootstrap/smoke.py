"""Explicit smoke scenarios; the provider scripts intent, never publisher values.

Select statistics or documents through RAIL_SCRIPTED_SCENARIO. This transport
does not classify question text and is never used for a hosted/course profile.
"""
import json
import os
from uuid import uuid4


def reply(name, arguments):
    return dict(tool_call=dict(name=name,arguments=arguments,call_id=str(uuid4())),output=None,
        usage=dict(input=1,output=1,cached=0,cache_write=0,reasoning=0),
        provider_request_id='scripted-quickstart',ttft=None)


class Transport:
    def __init__(self, scenario):
        if scenario not in ('statistics','documents'):
            raise ValueError('Choose the statistics or documents smoke scenario')
        self.scenario = scenario
        from tests.engine.RL.smoke_cli import ScriptedTransport
        self.statistics = ScriptedTransport('scripted')
        # The explicit scenario must quote the guide's question exactly so the
        # planner can prove its origin; no question interpretation happens here.
        self.statistics.model.value['measures'][0]['from'] = {'heard': 'rail passenger-km'}

    def __call__(self, profile, payload, **bounds):
        selected = payload.get('tool_choice')
        choice = selected.get('name') if isinstance(selected,dict) else None
        if choice == 'route_decision':
            return reply('route_decision',dict(skill_id='statistics' if self.scenario=='statistics'
                else 'document-question',second_choice=None,lookups=[]))
        if choice == 'summary_draft':
            item = next(i for i in reversed(payload['input']) if i.get('role')=='user')
            content = item['content']
            if isinstance(content,list): content = ''.join(i['text'] for i in content if 'text' in i)
            data = json.loads(content)
            return reply('summary_draft',dict(version='summary-draft/1',sentences=[
                dict(fact_id=f['id'],form='point',segments=data['forms']['point']) for f in data['facts'][:2]]))
        if self.scenario == 'statistics':
            return self.statistics(profile,payload,**bounds)
        history = [json.loads(i['output']) for i in payload['input'] if i.get('type')=='function_call_output']
        if not history:
            return reply('docs_search',dict(query='Kostensteigerungen',document_id=None,project_id=None,
                language=None,doc_type=None,date_from=None,date_to=None,limit=8,cursor=None,as_of=None))
        if len(history)==1:
            hit=history[0]['result']['data']['hits'][0]
            return reply('docs_read',dict(passage_id=hit['passage_id'],document_id=None,page=None,offset=0,max_chars=1500))
        if len(history)==2:
            return reply('render_widget',dict(handle=history[1]['result']['handle'],preset='table',title=None))
        window=history[1]['result']['data']; widget=history[2]['result']['data']
        return reply('final_answer',dict(status='completed',reason=None,answer_type='passage',
            claims=[dict(id='c1',text='{q1}',relation='quoted',evidence_ids=[window['evidence_id']],value_refs=[],
                quote_refs=[dict(ref='q1',passage_id=window['passage_id'],start=window['start'],end=window['end'])],
                corroborated_by=[],independence=None)],verdicts=[],coverage=[],
            widget_refs=[dict(widget_id=widget['widget_id'],version=widget['version'])],
            limitations=[],question=None,next_actions=[]))


def main():
    if os.environ.get('RAIL_MODEL_PROFILE') != 'scripted':
        raise SystemExit('Smoke transport requires the scripted profile')
    from railway_engine.models import Gateway
    from railway_engine.runtime.loop import ports
    from railway_engine.api.stream.cli import main as serve
    class SmokeGateway(Gateway):
        def __init__(self,*args,**kwargs):
            kwargs['transport']=Transport(os.environ.get('RAIL_SCRIPTED_SCENARIO','statistics'))
            super().__init__(*args,**kwargs)
    ports.Gateway = SmokeGateway
    serve(['serve','--host','0.0.0.0','--port','8000'])


if __name__=='__main__':
    main()
