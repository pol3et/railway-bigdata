"""Persisted answers, native source replays and consent under the real host."""
import asyncio
import json
import pytest
from uuid import uuid4

from railway_engine.api.stream.store import Store
from railway_engine.runtime.loop.summary import form_segments
from . import test_planner_runtime as harness
from .test_gap_offers import fixture


class NarratingPorts(harness.ScriptedPorts):
    fail_summary=False
    async def complete(self, messages, tools, ctx, step, **kwargs):
        if kwargs.get('phase') == 'final':
            self.model_calls += 1
            if self.fail_summary:
                raise RuntimeError('Scripted narrator outage')
            assert kwargs['tool_choice'] == 'summary_draft'
            assert tools[0]['strict']
            payload = json.loads(messages[-1]['content'])
            # The scripted narrator chooses one checked fact; no values enter
            # this transport and no publisher text is exposed to its prompt.
            fact = payload['facts'][0]
            draft = dict(version='summary-draft/1',sentences=[dict(fact_id=fact['id'],form='value_first',segments=form_segments('value_first'))])
            return dict(tool_call=dict(name='summary_draft',arguments=draft),cost={'settled':0},model_attempt_id=str(uuid4()))
        return await super().complete(messages,tools,ctx,step,**kwargs)


@pytest.mark.parametrize('outage',[False,True])
def test_hungary_answer_separate_source_return_and_reopen(db,ctx,monkeypatch,outage):
    monkeypatch.setattr(NarratingPorts,'fail_summary',outage)
    monkeypatch.setattr(harness,'ScriptedPorts',NarratingPorts)
    from railway_engine.runtime.loop import gap_offers
    checked=[]; original=gap_offers.recheck_gap_offer
    def recheck(proof, frozen, **kwargs):
        checked.append(proof['gap_offer']['kind'])
        return original(proof,frozen,**kwargs)
    monkeypatch.setattr(gap_offers,'recheck_gap_offer',recheck)
    p,_,cc,_=fixture()
    stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
    boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Collaborative statistics proof'))
    events,live,ports,observation=asyncio.run(harness.run_request(db,stream,harness.text_request(boot,cc['question']),harness.plan_calls(p.ask)))
    assert events[-1]['data']['status']=='partial',events[-1]
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    assert answer['summary']['source']==('fallback' if outage else 'model')
    assert len(observation['model_calls'])==4 and observation['model_calls'][-1]['phase']=='final'
    assert [o['metadata']['kind'] for o in answer['gap_offers']['items']]==['separate_source','common_interval']
    assert not any(a['kind']=='search_web' for a in answer['next_actions'])
    assert len(answer['widget_refs'])==1
    initial=stream.snapshot(boot['report_id'])
    display=next(part['display'] for part in initial['parts'] if part['part']['type']=='data-answer')
    assert display['summary']==answer['summary']
    source_action=answer['gap_offers']['items'][0]['action']
    click=boot|dict(client_request_id=str(uuid4()),message=None,selection=[],answer_to=None,action=source_action)
    child,child_ctx,chip_ports,child_obs=asyncio.run(harness.run_request(db,stream,click))
    assert child[-1]['data']['status']=='completed',child[-1]
    assert chip_ports.model_calls==0 and child_obs['model_calls']==[]
    child_answer=next(e['data'] for e in child if e['type']=='data-answer')
    assert child_answer['summary']['source']=='fallback'
    assert 'Interurban' in child_answer['linked_view']['definition']
    assert checked==['separate_source','separate_source']
    assert {c['unit'] for c in child_obs['cells']}=={'MIO_PAS'}
    assert {c['period'] for c in child_obs['cells']}=={str(y) for y in range(2015,2021)}
    assert child_obs['ask']['steps']==[] and [g['id'] for g in child_obs['ask']['geos']]==['HU']
    assert stream.admit(click)['replayed']  # Same request never executes again.
    again=stream.snapshot(boot['report_id'])
    assert next(part['display'] for part in again['parts'] if part['run_id']==live['agent_run_id'] and part['part']['type']=='data-answer')==display
    back=boot|dict(client_request_id=str(uuid4()),message=None,selection=[],answer_to=None,action=child_answer['linked_view']['return_action'])
    returned,_,back_ports,back_obs=asyncio.run(harness.run_request(db,stream,back))
    assert returned[-1]['data']['status']=='partial' and back_ports.model_calls==0
    assert back_obs['ask']==observation['ask']
