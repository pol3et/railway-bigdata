"""Explicit deterministic demo; the real engine tools own all data and arithmetic."""
import json
import os
import psycopg
from railway_engine.runtime.loop.ports import Ports
from railway_engine.runtime.loop.service import Loop

class ScriptedModel:
    def __init__(self,question): self.question=question
    def complete(self,role,messages,*args,**kwargs):
        history=[json.loads(m['content']) for m in messages if m['role']=='tool']
        missing='2023' in self.question
        end='2023' if missing else '2014'
        n=len(history)
        if n==0:
            name='catalog_search'; arguments=dict(query='passenger kilometres',kind='metrics',metric_id=None,binding_id=None,dimension_id=None,limit=8,cursor=None,as_of=None)
        elif n==1:
            name='stats_query'; arguments=dict(metric_id='rail.passenger_km',binding_id=None,geo=['HU'] if missing else ['HU','AT'],frequency='A',period_from='2010',period_to=end,rollup_to=None,dim1=None,values1=[],dim2=None,values2=[],group_by=[],other_publishers='none',as_of=None)
        elif n==2:
            name='analyze'; arguments=dict(handle=history[1]['result']['handle'],recipe='difference',left_row_id=None,right_row_id=None,from_period='2010',to_period=end,base_period=None,per=['geo'])
        elif n==3:
            name='render_widget'; arguments=dict(handle=history[1]['result']['handle'],preset='line',title=None)
        else:
            w=history[3]['result']['data']; name='final_answer'
            arguments=dict(status='completed',reason=None,answer_type='comparison',claims=history[2]['metadata']['railway/claims'],verdicts=[],coverage=[],widget_refs=[dict(widget_id=w['widget_id'],version=w['version'])],limitations=[],question=None,next_actions=[])
        return dict(tool_call=dict(name=name,arguments=arguments,call_id='script-'+str(n)),cost={'settled':0})

async def run_turn(workspace_id,conversation_id,user_message,*,context,cancel,deadline):
    from contextlib import ExitStack
    with ExitStack() as stack:
        connections=[stack.enter_context(psycopg.connect(os.environ['RAIL_'+name+'_DATABASE_URL'],autocommit=True)) for name in ('API','EVIDENCE','WORKSPACE')]
        ports=Ports(*connections,ScriptedModel(user_message['message']['text']),evidence_url=os.environ['RAIL_EVIDENCE_URL'],workspace_url=os.environ['RAIL_WORKSPACE_URL'],cancel=cancel,deadline=deadline)
        async for e in Loop(ports).run(workspace_id,conversation_id,user_message,context=context,cancel=cancel,deadline=deadline): yield e
