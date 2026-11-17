"""Isolated CLI process transport injection; real gateway and SQL stay active.

Transcripts contain tool calls, not case labels or Observation objects. JSON
paths may reference previous tool results so handles are always runtime-owned.
"""
from contextlib import contextmanager
import asyncio
from copy import deepcopy
import json
import time
from uuid import uuid4
from .hosted import budget_limits,evaluation_settings


class ScriptedTransport:
    def __init__(self,steps):
        self.steps=deepcopy(steps);self.index=0
        try:self.loop=asyncio.get_running_loop()
        except RuntimeError:self.loop=None

    def __call__(self,profile,payload,*,deadline=None,cancel=None):
        if cancel is not None and cancel.is_set():raise TimeoutError('scripted call cancelled')
        if deadline is not None and time.monotonic()>=deadline:raise TimeoutError('scripted call deadline')
        if self.index>=len(self.steps):raise ValueError('scripted transcript exhausted')
        step=self.steps[self.index];self.index+=1
        outputs=[json.loads(i['output']) for i in payload.get('input',[]) if i.get('type')=='function_call_output']
        def resolve(value):
            if isinstance(value,dict) and '$tool_output' in value:
                if set(value)!={'$tool_output','path'}:raise ValueError('invalid transcript reference')
                try:
                    result=outputs[value['$tool_output']]
                    for key in value['path']:result=result[key]
                    return deepcopy(result)
                except (IndexError,KeyError,TypeError):raise ValueError('unavailable transcript reference') from None
            if isinstance(value,dict):return {k:resolve(v) for k,v in value.items()}
            if isinstance(value,list):return [resolve(v) for v in value]
            return value
        if step.get('error')=='timeout':raise TimeoutError('scripted provider deadline')
        if step.get('error')=='cancel':
            if self.loop is None or cancel is None:raise ValueError('cancel transcript requires an active runtime loop')
            self.loop.call_soon_threadsafe(cancel.set)
            raise TimeoutError('scripted provider cancelled after reservation')
        if step.get('error')=='provider':raise RuntimeError('scripted provider failure')
        call=None if step.get('empty') else dict(name=step['name'],arguments=resolve(step['arguments']),call_id='scripted-'+str(self.index))
        return dict(tool_call=call,output=None,usage=dict(input=1,output=1,cached=0,cache_write=0,reasoning=0),
            provider_request_id='scripted-'+uuid4().hex,ttft=None)


@contextmanager
def scripted_transport(steps,*,subset,campaign):
    """Use only in a dedicated evaluation process, never in a serving worker."""
    from railway_engine.runtime.loop import ports
    original=ports.Gateway
    class EvaluationGateway(original):
        def __init__(self,*args,**kwargs):
            super().__init__(*args,**kwargs,transport=ScriptedTransport(steps))
            self.settings=evaluation_settings(self.settings,subset=subset)
            self.budget_limits=budget_limits(subset,campaign,self.budget_limits)
            self.interactive_window=False;self.calls=0
        def complete(self,role,messages,tools,output_schema,images,run_ref,priority,**kwargs):
            if self.calls>=6:raise ValueError('evaluation model call limit')
            self.calls+=1
            if kwargs.get('max_output_tokens',2048)>2048:raise ValueError('evaluation output token limit')
            return super().complete('eval.case',messages,tools,output_schema,images,run_ref,'batch',**kwargs)
    ports.Gateway=EvaluationGateway
    try:yield
    finally:ports.Gateway=original
