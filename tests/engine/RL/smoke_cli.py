"""Test boundary: replace only the outbound model transport; use the real CLI."""
from contextlib import contextmanager
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import runpy
import sys
from uuid import uuid4

from railway_engine.models import Gateway
from railway_engine.runtime.loop import ports
from tests.engine.RL.support import Scripted


class ScriptedTransport:
    def __init__(self,case):
        self.model=Scripted(missing=case=='refusal',poison=case=='poison')

    def __call__(self,profile,payload,**bounds):
        messages=[]
        for item in payload['input']:
            if item.get('type')=='function_call_output':
                messages.append({'role':'tool','content':item['output']})
        if payload.get('tool_choice') == {'type':'function','name':'route_decision'}:
            # This explicit statistics scenario scripts the provider boundary;
            # it never classifies question text or bypasses host route checks.
            reply=dict(tool_call=dict(name='route_decision',call_id=str(uuid4()),
                arguments=dict(skill_id='statistics',second_choice=None,lookups=[])),cost=dict(settled=0))
        else:
            reply=self.model.complete('analyst',messages,None,None,None,None,None)
        return reply | dict(output=None,usage={'input':1,'output':1,'cached':0,'cache_write':0,'reasoning':0},
            provider_request_id='scripted-test',ttft=None)


class ScriptedGateway(Gateway):
    def __init__(self,*args,**kwargs):
        kwargs['transport']=ScriptedTransport(os.environ['RAIL_SMOKE_CASE'])
        super().__init__(*args,**kwargs)


if __name__=='__main__':
    ports.Gateway=ScriptedGateway
    sys.argv=['railway_engine',*sys.argv[1:]]
    runpy.run_module('railway_engine',run_name='__main__')
