"""Draft intent fixtures through the real planner and scoped preview ports."""
import asyncio
from copy import deepcopy
import json
import os
from pathlib import Path
import time
from uuid import uuid4

from tests.engine.RL.planner_support import encode_ask
from railway_engine.runtime.loop.observation import ObservationBuilder
from railway_engine.runtime.loop.planning import plan_statistics
from railway_engine.runtime.loop.ports import Ports, TurnFailure
from railway_engine.runtime.loop.turn_state import BudgetedPorts, TurnState
from railway_engine.skills.registry import load_registry
from railway_engine.skills.run import SkillRun
from railway_engine.skills.selection import Selection
from tests.engine.TE.conftest import db, ctx
from .arithmetic_fixtures import publish_arithmetic_cells, scripted_bank_asks
from .test_arithmetic_system import new_context


class IntentPorts(Ports):
    """Only outbound model calls are scripted; no fake ledger receipts."""
    def __init__(self, db, value):
        super().__init__(db, db, db, None, evidence_url='', workspace_url='',
                         cancel=asyncio.Event(), deadline=time.monotonic()+45)
        self.value=value
        self.calls=[]

    async def complete(self, messages, tools, context, step, **kwargs):
        assert kwargs['tool_choice']=='required'
        assert kwargs['phase'] in ('plan','repair')
        if not self.calls:
            name='catalogue_search'
            args={'lookups':[{'kind':'metric','text':self.value['measures'][0]['metric']}]}
        elif any(step['op']=='aggregate' and step['fn']=='sum' for step in self.value['steps']):
            # Country sum is deliberately absent from model tools. Script its
            # permitted decline with two alternatives, never an invalid call.
            name='decline'
            alternatives=[]
            for operation in ({'op':'rank','order':'desc'},
                              {'op':'aggregate','fn':'median','across':'geo','missing':'available'}):
                alternative=deepcopy(self.value)
                alternative['steps']=[{'op':'select_point','period':self.value['period']['to']},operation]
                alternative['outputs']=[{'show':'step','step':1}]
                alternatives.append(dict(label='Reporting-country alternative',ask=encode_ask(alternative)))
            args=dict(reason='Country totals cannot be computed from member cells.',alternatives=alternatives)
        else:
            name='submit_plan'
            args=dict(ask=encode_ask(self.value), patch=None, base_ref=None)
        assert name in {tool['name'] for tool in tools}
        self.calls.append(dict(name=name, phase=kwargs['phase']))
        return dict(tool_call=dict(name=name,arguments=args,call_id=str(uuid4())),cost={'settled':0})


def test_twelve_draft_arithmetic_asks_through_scripted_planner(db, ctx):
    fixture=publish_arithmetic_cells(db)
    stamp=db.execute('SELECT clock_timestamp()').fetchone()[0].isoformat().replace('+00:00','Z')
    ctx=ctx|dict(source_asof=stamp,system_asof=stamp)
    registry=load_registry()
    skill=registry.active['statistics']
    assert skill.manifest['status']=='active'
    run=SkillRun(Selection(skill,registry.digest,'statistics','direct','synthetic draft bank'))
    before=db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0]
    rows=[]
    for ident,case,value,trusted in scripted_bank_asks():
        context=new_context(db,ctx)
        raw=IntentPorts(db,value)
        raw.skill_run=run
        turn=TurnState(deadline=raw.deadline,cancel=raw.cancel)
        turn.record_sequence()  # new_context already recorded the snapshot call.
        observation=ObservationBuilder(context['agent_run_id'],turn,heard=case['question'])
        request=dict(message={'text':case['question']},selection=[],answer_to=None)
        outcome=None
        error=None
        try:
            outcome=asyncio.run(plan_statistics(BudgetedPorts(raw,turn),request,context,
                turn=turn,observation=observation,skill_run=run,trusted_context=trusted))
        except TurnFailure as exc:
            error=exc.code
        codes=list(dict.fromkeys(code for attempt in observation.record['compile_attempts'] for code in attempt['violations']))
        if ident in ('AR2','AR3','AR4','AR6','AF2','AF5'):
            assert outcome is not None and outcome.frozen is not None,(ident,error,codes)
        else:
            assert (codes or raw.calls[-1]['name']=='decline') and (error is not None or outcome.options or outcome.partial_reason),(ident,error,codes)
            if outcome and outcome.partial_reason:
                assert set(outcome.partial_reason.split(', ')) <= set(codes)
                assert outcome.frozen.pipeline.ask['steps']==[]
                assert outcome.frozen.pipeline.ask['not_applied'][-1]['why']=='unsupported_operation'
        if ident=='AR5': assert 'P-UNIT-1' in codes
        rows.append(dict(id=ident,question=case['question'],ask=deepcopy(value),draft=True,confirmed=False,
            mode='scripted intent through plan_statistics and production scoped preview ports',
            outcome='checked_partial' if outcome and outcome.partial_reason else 'accepted' if outcome and outcome.frozen else 'checked_choices' if outcome else 'blocked',
            error=error,violations=codes,calls=deepcopy(raw.calls),
            pipeline=outcome.frozen.pipeline.to_dict() if outcome and outcome.frozen else None,
            option_count=len(outcome.options) if outcome else 0,
            phases=deepcopy(observation.record['phases']),
            pre_A5_alternative=ident=='AR4',interface_conflict=ident=='AR5'))
    assert len(rows)==12
    assert db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0]==before
    if out:=os.environ.get('RAIL_ARITH_PLANNER_OUT'):
        folder=Path(out)
        folder.mkdir(parents=True,exist_ok=True)
        (folder/'planner-bank.json').write_text(json.dumps(dict(fixture=fixture,skill_version=skill.version,
            skill_sha256=skill.pins_sha256,cases=rows,live_calls=0,cost_micro_usd=0,
            limitation='Direct planner proof with trusted scripted intent fixtures; not full-loop language-quality evaluation or confirmed labels.'),indent=2)+'\n')
