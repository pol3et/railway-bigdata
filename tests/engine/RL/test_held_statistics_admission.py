"""A routing mistake or unchecked decline cannot establish data absence."""
import asyncio

from railway_engine.calculations.contracts import validator
from railway_engine.runtime.loop.unavailable import scope_answer
from .test_agentic_planning import fixture, call


def test_read_only_coverage_keeps_recorded_switch_available(monkeypatch):
    # A lookup must not consume the only authorized route correction.
    run, ports, _, _ = fixture(monkeypatch, [
        call('catalogue_coverage', dict(metric='rail.passenger_km', geos=['CZ'],
            geo_set=None, frequency='A', period_from='2016', period_to='2016')),
        call('wrong_skill', {'skill_id': 'widget-edit'})], selected=True)
    ports.lookup_result = dict(cells_observed=1, binding_id='eurostat.rail_pa_total.mio_pkm')
    outcome = asyncio.run(run())
    assert outcome.switch == 'widget-edit'
    assert outcome.unavailable is None and outcome.not_held is None


def test_unchecked_decline_is_insufficient_evidence_not_proof_of_absence():
    answer = scope_answer("What was Czechia's Eurostat annual rail freight in 2017 in million tonne-km?")
    validator('schema/answer.schema.json').validate(answer)
    assert answer['coverage'][0]['state'] == 'insufficient_evidence'
    assert not answer['claims']


def test_refusal_with_observed_coverage_must_offer_recorded_handoff(monkeypatch):
    from railway_engine.skills.registry import load_registry
    from railway_engine.skills.run import SkillRun
    from railway_engine.skills.selection import Selection
    from railway_engine.runtime.loop import planning
    from railway_engine.runtime.loop.observation import ObservationBuilder
    from railway_engine.runtime.loop.turn_state import BudgetedPorts, TurnState
    from types import SimpleNamespace
    import time
    registry = load_registry()
    skill = SkillRun(Selection(registry.skills['refusal'], registry.digest, 'unavailable', 'model', 'route_decision'))
    turn = TurnState(deadline=time.monotonic()+45, cancel=asyncio.Event())
    observation = ObservationBuilder('00000000-0000-4000-8000-000000000001', turn, heard='annual freight')
    class Ports:
        gateway = None
        def check(self, reserve=0): pass
        async def planning_context(self, ctx):
            return SimpleNamespace(catalogue={}, lookup_data={}, lookup_sha256='a'*64)
        async def record(self, ctx, seq, name, args): return ctx
        async def catalogue_lookup(self, ctx, name, args):
            return dict(cells_observed=1, binding_id='eurostat.rail_go_total.mio_tkm')
        async def complete(self, messages, tools, ctx, step, **kwargs):
            names = {t['name'] for t in tools}
            if step == 0:
                name, args = 'catalogue_coverage', dict(metric='rail.freight_tonne_km', geos=['CZ'],
                    geo_set=None, frequency='A', period_from='2017', period_to='2017')
            else:
                assert names == {'wrong_skill'}  # Observed cells cannot end in decline/report_not_held.
                name, args = 'wrong_skill', {'skill_id': 'statistics'}
            return dict(cost={'settled': 0}, tool_call=dict(call_id=str(step), name=name, arguments=args))
    async def run():
        return await planning.plan_statistics(BudgetedPorts(Ports(), turn), {'message': {'text': 'annual freight'}}, {},
            turn=turn, observation=observation, skill_run=skill, trusted_context={}, second_choice='statistics')
    outcome = asyncio.run(run())
    assert outcome.switch == 'statistics' and outcome.unavailable is None
