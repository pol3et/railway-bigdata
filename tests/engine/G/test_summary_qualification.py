from railway_engine.models.composition import scripted_profile
from railway_engine.models.qualification import qualify
import asyncio
import time
from types import SimpleNamespace
import pytest


def test_final_summary_deadline_preserves_publication_time():
    from railway_engine.runtime.loop.ports import Ports
    calls=[]
    gateway=SimpleNamespace(summary_qualified=True,settings=SimpleNamespace(role=lambda role:{'priority':'interactive'}),
        complete=lambda *args,**kwargs:calls.append(kwargs) or {'ok':True})
    ports=Ports(None,None,None,gateway,evidence_url='',workspace_url='',cancel=asyncio.Event(),deadline=time.monotonic()+45)
    start=time.monotonic()
    asyncio.run(ports.complete([], [{'name':'summary_draft'}], {'agent_run_id':'test'},0,phase='final',tool_choice='summary_draft'))
    assert start < calls[0]['deadline'] <= start+5.5
    assert ports.deadline > calls[0]['deadline']+8


@pytest.mark.parametrize('remaining', [10, 0])
def test_optional_summary_rechecks_allowance_after_async_guard_preparation(remaining):
    from railway_engine.runtime.loop.ports import Ports
    from railway_engine.runtime.loop.turn_state import BudgetedPorts, TurnState
    from railway_engine.runtime.loop.summary import summarize
    from tests.engine.RL.test_summary_draft import fixture
    calls = []
    gateway = SimpleNamespace(summary_qualified=True,
        settings=SimpleNamespace(role=lambda role: {'priority':'interactive'}),
        complete=lambda *args, **kwargs: calls.append(kwargs) or {'ok':True})
    deadline = time.monotonic()+45
    turn = TurnState(deadline=deadline, cancel=asyncio.Event())
    turn.cost = 17  # Retain an earlier settled call when narration never starts.
    raw = Ports(None,None,None,gateway,evidence_url='',workspace_url='',cancel=turn.cancel,deadline=deadline)
    async def guard(*args):
        turn.clock = lambda: turn.deadline-remaining
    raw.record_guard = guard
    answer, result = fixture()
    summary = asyncio.run(summarize(BudgetedPorts(raw, turn), {}, answer, [result], turn=turn))
    assert not calls
    assert summary['source'] == 'fallback' and summary['sentences']
    assert turn.cost == 17


def test_summary_has_a_forced_schema_qualification_in_live_startup():
    from railway_engine.runtime.loop.summary import qualification_draft, summary_schema_sha256
    from railway_engine.api.stream.bootstrap import LIVE_QUALIFICATION_CHECKS, scripted_qualification
    assert 'forced_summary' in LIVE_QUALIFICATION_CHECKS
    calls = []
    def probe(case, payload):
        calls.append(payload)
        return dict(cost={'settled': 0}, tool_call=dict(name='summary_draft', arguments=qualification_draft()))
    record = qualify(scripted_profile(), probe, cases=['forced_summary'])
    assert record['outcomes']['forced_summary'] is True and len(calls) == 1
    assert record['summary_schema_sha256'] == summary_schema_sha256()
    assert scripted_qualification()['outcomes']['forced_summary'] is True


def test_summary_qualification_rejects_wrong_tool_and_unbound_number():
    from railway_engine.runtime.loop.summary import qualification_draft
    for name in ['wrong_tool', 'summary_draft']:
        draft = qualification_draft()
        if name == 'summary_draft': draft['sentences'][0]['segments'][1]['text'] = 'two'
        record = qualify(scripted_profile(), lambda *_: dict(tool_call=dict(name=name, arguments=draft)), cases=['forced_summary'])
        assert record['outcomes']['forced_summary'] is False
