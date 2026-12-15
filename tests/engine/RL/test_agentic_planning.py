"""Control-flow tests with small fakes of the frozen ports and wire decoder."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
import time
from itertools import count

import pytest

from railway_engine.ask.compile import CompileError
from railway_engine.runtime.loop.observation import ObservationBuilder
from railway_engine.runtime.loop.ports import TurnFailure
from railway_engine.runtime.loop.turn_state import BudgetedPorts, TurnState


ASK = {'schema': 'ask/2', 'skill': 'statistics', 'steps': [], 'not_applied': []}
CALL_IDS = count()


def call(name, arguments=None):
    return dict(tool_call=dict(name=name, arguments=arguments or {}, call_id=f'script-{next(CALL_IDS)}'), cost={'settled': 0})


def submit(ask=None):
    return call('submit_plan', dict(ask=deepcopy(ask or ASK), patch=None, base_ref=None))


def fixture(monkeypatch, replies, *, reject=0, selected=False, base=None, safe=False, question='user words'):
    from railway_engine.runtime.loop import planning
    # Schema/decoder correctness has separate foundation tests; these fakes
    # isolate dispatch, retries, and explicit runtime policy propagation.
    monkeypatch.setattr(planning, 'decode_plan_call', lambda name, args, **kwargs: args)
    monkeypatch.setattr(planning, 'plan_tools', lambda *args, **kwargs:
        [dict(name=n, parameters={}, description=n) for n in
         (('catalogue_search', 'catalogue_coverage', 'submit_plan', 'ask_user', 'decline') + (('wrong_skill',) if kwargs.get('second_choice') else ()))])
    operations = ('select_point', 'rank', 'top_n', 'change.pct')
    skill = SimpleNamespace(id='statistics', version='1.0', operations=operations,
                            rules=('plan',), pins_sha256='a'*64, recipes=())
    skill_run = SimpleNamespace(skill=skill, tools=('catalogue_search','catalogue_coverage','submit_plan','ask_user','decline','wrong_skill'), instructions='Read the user question; use only catalogue data.')
    turn = TurnState(deadline=time.monotonic()+45, cancel=asyncio.Event())
    observation = ObservationBuilder('00000000-0000-4000-8000-000000000001', turn, heard='user words')

    class Ports:
        def __init__(self):
            self.calls, self.compiles, self.lookups, self.compile_contexts = [], [], [], []
            self.queue = list(replies)
            self.lookup_result = {'results': []}

        def check(self, reserve=0): pass

        async def planning_context(self, ctx):
            return SimpleNamespace(catalogue={'metrics': [], 'bindings': [], 'terms': [],
                'observations': [{'value_num': '999999', 'source_body': 'SOURCE_INJECTION'}]},
                                   lookup_data={}, lookup_sha256='b'*64,
                                   source_asof='2026-11-17T00:00:00Z', system_asof='2026-11-17T00:00:00Z')

        async def catalogue_lookup(self, ctx, name, arguments):
            self.lookups.append((name, arguments))
            return deepcopy(self.lookup_result)

        async def complete(self, messages, tools, ctx, step, **kwargs):
            self.calls.append((deepcopy(messages), deepcopy(tools), kwargs))
            reply = self.queue.pop(0)
            if isinstance(reply, Exception): raise reply
            return deepcopy(reply)

        async def record(self, ctx, seq, name, arguments):
            return ctx

        async def preview_statistics(self, ctx, ask, *, question, trusted_context, skill):
            assert skill.skill_id == 'statistics' and skill.operations == operations
            self.compiles.append(deepcopy(ask))
            self.compile_contexts.append(dict(question=question, trusted_context=deepcopy(trusted_context)))
            if len(self.compiles) <= reject:
                raise CompileError('P-GEO-1', [dict(rule='P-GEO-1', severity='block', path='/steps/0',
                    message='A cross-country sum is forbidden.', user_sentence='Use published values.',
                    detail={}, repairs=[], caveat=None, facts={}, fix_options=[
                        dict(id='rank', label='Rank countries', patch={'steps': [{'op': 'rank', 'order': 'desc'}]},
                             safe=safe, generator='rank_members', pipeline_sha256='c'*64),
                        dict(id='published', label='Published aggregate', patch={'steps': []},
                             safe=False, generator='use_published_aggregate', pipeline_sha256='d'*64)])])
            p = SimpleNamespace(ask=deepcopy(ask), coverage={'observed': 2}, assumptions=(), corrections=(),
                understood_as='Checked fixture reading',
                not_applied=(), sha256='e'*64, snapshot_sha256='f'*64, rules_sha256='1'*64,
                to_dict=lambda: {'schema': 'pipeline/1'})
            return SimpleNamespace(pipeline=p, snapshot={}, manifest_handle='frozen')

    raw = Ports()
    ports = BudgetedPorts(raw, turn)
    request = dict(message={'text': question}, selection=[{'widget_id': 'selected'}] if selected else [],
                   answer_to=None, report_id=None)
    async def run():
        return await planning.plan_statistics(ports, request, {}, turn=turn, observation=observation,
                                             skill_run=skill_run, trusted_context={}, base=base, second_choice='widget-edit' if selected else None)
    return run, raw, turn, observation


def test_lookup_then_plan_uses_required_choice_and_explicit_policy(monkeypatch):
    run, ports, turn, obs = fixture(monkeypatch, [call('catalogue_search', {'lookups': [{'text': 'user', 'kind': 'geo'}]}), submit()])
    outcome = asyncio.run(run())
    assert outcome.frozen.pipeline.ask == ASK
    assert len(ports.lookups) == 1 and len(ports.compiles) == 1
    assert all(c[2] == {'phase': 'plan', 'tool_choice': 'required'} for c in ports.calls)
    assert {t['name'] for t in ports.calls[0][1]} == {'catalogue_search','catalogue_coverage','submit_plan','ask_user','decline'}
    assert 'wrong_skill' not in {t['name'] for t in ports.calls[1][1]}
    assert len(turn.models) == 2 and len(turn.tools) == 2


def test_repair_cannot_drop_requested_conversion_to_pass(monkeypatch):
    from tests.engine.AP.fixtures import ask
    from .intent_fixtures import requirement
    value=ask(); value.update(steps=[],outputs=[{'show':'series'}],
        requested=[requirement('unit_scale',unit='MIO_T')])
    dropped=deepcopy(value); dropped['requested']=[requirement('series')]
    run,ports,turn,obs=fixture(monkeypatch,[submit(value),submit(dropped)])
    outcome=asyncio.run(run())
    assert outcome.partial_reason.startswith('REQUEST_COVERAGE')
    assert len(turn.models)==2
    assert len([check for check in obs.record['checks'] if check['passed'] is False])==2
    assert len(ports.compiles)==1 and ports.compiles[0]['steps']==[]
    assert ports.compiles[0]['not_applied'][-1]['why']=='unsupported_operation'


def test_decline_question_discloses_verified_unheld_identity_not_similar_candidates(monkeypatch):
    alternatives=[dict(label='Held option',ask=deepcopy(ASK)) for _ in range(2)]
    run,raw,_,_=fixture(monkeypatch,[call('catalogue_search'),call('decline',
        dict(reason='Australia is not held.',alternatives=alternatives))])
    raw.lookup_result={'results':[dict(kind='geo',candidates=[
        dict(id='AU',label='Australia',held=False,evidence={'match':'exact_name'}),
        dict(id='SO',label='Somalia',held=False,evidence={'match':'inflected_or_similar'}),
        dict(id='AT',label='Austria',held=True,evidence={'match':'inflected_or_similar'})])]}
    outcome=asyncio.run(run())
    assert 'Australia is not held.' in outcome.question
    assert 'Somalia' not in outcome.question and 'Austria' not in outcome.question
    assert outcome.frozen is None and len(outcome.options)==2


def test_exact_unheld_scope_decline_proves_absence(monkeypatch):
    run, raw, _, _ = fixture(monkeypatch, [call('catalogue_search'),
        call('decline', dict(reason='Unavailable', alternatives=[]))], question='Rail passengers in Australia')
    raw.lookup_result = {'results': [dict(kind='geo', candidates=[
        dict(id='AU', label='Australia', held=False, evidence={'match': 'exact_name'})])]}
    outcome = asyncio.run(run())
    assert 'Australia is not held.' in outcome.question
    assert outcome.unavailable['coverage'][0]['state'] == 'not_covered'


def test_exact_display_label_is_host_proved_without_changing_measure(monkeypatch):
    from types import MethodType
    value=deepcopy(ASK)|{'measures':[{'metric':'rail.passenger_km','from':{'heard':'Rail passenger-kilometres'}}]}
    run,raw,_,_=fixture(monkeypatch,[call('catalogue_search'),submit(value)],question='Rail passenger-kilometres in AT')
    original=raw.planning_context
    async def catalogue(self,ctx):
        turn=await original(ctx)
        turn.catalogue['metrics']=[{'metric_key':'rail.passenger_km','label':'Rail passenger-kilometres','status':'accepted'}]
        return turn
    raw.planning_context=MethodType(catalogue,raw)
    outcome=asyncio.run(run())
    assert raw.compiles[0]['measures']==[{'metric':'rail.passenger_km','from':{'context':'catalogue.exact_label'}}]
    assert outcome.compile_context['trusted_context']=={'catalogue.exact_label':['rail.passenger_km']}


def test_wrong_skill_is_offered_before_a_terminal_plan(monkeypatch):
    run, ports, turn, _ = fixture(monkeypatch, [call('wrong_skill', {'skill_id': 'widget-edit'})], selected=True)
    outcome = asyncio.run(run())
    assert outcome.switch == 'widget-edit' and outcome.frozen is None
    assert {t['name'] for t in ports.calls[0][1]} == {'catalogue_search','catalogue_coverage','submit_plan','ask_user','decline','wrong_skill'}
    assert not ports.compiles and len(turn.models) == 1


def test_two_repair_calls_then_compiled_choices_no_execution(monkeypatch):
    proposals=[submit(ASK|{'steps':[{'op':'select_point','period':year}]}) for year in ('2010','2011','2012')]
    run, ports, turn, obs = fixture(monkeypatch, [call('catalogue_search'), *proposals], reject=3)
    outcome = asyncio.run(run())
    assert outcome.frozen is None and len(outcome.options) == 2
    assert [c[2]['phase'] for c in ports.calls] == ['plan', 'plan', 'repair', 'repair']
    assert 'P-GEO-1' in str(ports.calls[2][0])
    assert len(ports.compiles) == 5  # three proposals, two freshly checked choices
    assert turn.repairs == 2


@pytest.mark.parametrize('reply', [dict(cost={'settled': 0}), call('final_answer'),
    dict(tool_calls=[{'name': 'catalogue_search'}, {'name': 'submit_plan'}], cost={'settled': 0})])
def test_empty_wrong_or_multiple_tools_fail_before_compile(monkeypatch, reply):
    run, ports, turn, _ = fixture(monkeypatch, [reply])
    with pytest.raises(TurnFailure) as error:
        asyncio.run(run())
    assert error.value.code == 'INVALID_MODEL_OUTPUT'
    assert not ports.compiles and not ports.lookups
    assert len(turn.models) == 1


def test_provider_failure_is_honest_without_grammar_fallback(monkeypatch):
    run, ports, turn, _ = fixture(monkeypatch, [TurnFailure('MODEL_UNAVAILABLE', 'Unavailable')])
    with pytest.raises(TurnFailure) as error:
        asyncio.run(run())
    assert error.value.code == 'MODEL_UNAVAILABLE'
    assert not ports.compiles and len(turn.models) == 1 and turn.cost is None


def test_recorded_switch_survives_read_only_lookup(monkeypatch):
    run, ports, turn, _ = fixture(monkeypatch, [call('catalogue_search'), call('wrong_skill', {'skill_id': 'widget-edit'})], selected=True)
    outcome = asyncio.run(run())
    assert outcome.switch == 'widget-edit' and not ports.compiles


def test_planning_inputs_never_contain_observation_values_or_source_bodies(monkeypatch):
    run, ports, _, _ = fixture(monkeypatch, [call('catalogue_search'), submit()])
    asyncio.run(run())
    assert '999999' not in str(ports.calls)
    assert 'SOURCE_INJECTION' not in str(ports.calls)
    assert 'user words' in str(ports.calls)


def test_six_model_calls_stop_before_seventh_dispatch(monkeypatch):
    replies = [call('catalogue_search', {'lookups': [{'text': f'term-{i}', 'kind': 'geo'}]}) for i in range(7)]
    run, ports, turn, observation = fixture(monkeypatch, replies)
    with pytest.raises(TurnFailure) as error:
        asyncio.run(run())
    assert error.value.code == 'BUDGET_REACHED'
    assert len(ports.calls) == 6 and len(ports.lookups) == 6
    assert not ports.compiles
    assert len(observation.record['phases']) == 6


def test_duplicate_model_call_identity_cannot_dispatch_twice(monkeypatch):
    repeated = call('catalogue_search', {'lookups': [{'text': 'user', 'kind': 'geo'}]})
    run, ports, turn, _ = fixture(monkeypatch, [repeated, repeated])
    with pytest.raises(TurnFailure) as error:
        asyncio.run(run())
    assert error.value.code == 'NO_PROGRESS'
    assert len(ports.lookups) == 1 and not ports.compiles


def test_selected_patch_retains_original_provenance_without_prompting_history(monkeypatch):
    base=dict(stored_ask_ref=dict(ask_id='saved',version=1),ask=deepcopy(ASK),
              compile_context=dict(question='ORIGINAL_PRIVATE_PROSE',trusted_context={'saved': ['AT']}))
    patch={'steps':[{'op':'rank','order':'desc'}]}
    run,ports,_,_=fixture(monkeypatch,[call('catalogue_search'),call('submit_plan',
        dict(ask=None,patch=patch,base_ref=base['stored_ask_ref']))],selected=True,base=base)
    outcome=asyncio.run(run())
    assert outcome.frozen.pipeline.ask['steps']==patch['steps']
    assert ports.compile_contexts[-1]['question']=='ORIGINAL_PRIVATE_PROSE\nuser words'
    assert ports.compile_contexts[-1]['trusted_context']=={'saved':['AT']}
    assert outcome.compile_context==ports.compile_contexts[-1]
    assert 'ORIGINAL_PRIVATE_PROSE' not in str(ports.calls)


def test_selected_new_ask_uses_current_question_instead_of_old_prose(monkeypatch):
    base=dict(stored_ask_ref=dict(ask_id='saved',version=1),ask=deepcopy(ASK),
              compile_context=dict(question='ORIGINAL_PRIVATE_PROSE',trusted_context={'saved':['AT']}))
    run,ports,_,_=fixture(monkeypatch,[call('catalogue_search'),submit()],selected=True,base=base)
    outcome=asyncio.run(run())
    assert outcome.compile_context['question']=='user words'
    assert 'ORIGINAL_PRIVATE_PROSE' not in str(ports.calls)


def test_control_flow_uses_real_foundation_wire_and_decoder(monkeypatch):
    from railway_engine.runtime.loop import planning
    from railway_engine.ask.wire import encode_ask,plan_tools,decode_plan_call
    from tests.engine.AP.fixtures import ask
    value=ask()
    replies=[call('catalogue_search',{'lookups':[{'text':'passengers','kind':'metric'}]}),
             call('submit_plan',dict(ask=encode_ask(value),patch=None,base_ref=None))]
    run,ports,_,_=fixture(monkeypatch,replies)
    monkeypatch.setattr(planning,'plan_tools',plan_tools)
    monkeypatch.setattr(planning,'decode_plan_call',decode_plan_call)
    outcome=asyncio.run(run())
    assert outcome.frozen.pipeline.ask==value
    assert all(tool['strict'] for _,definitions,_ in ports.calls for tool in definitions)


def test_real_wire_rejects_partial_objects_before_compilation(monkeypatch):
    from railway_engine.runtime.loop import planning
    from railway_engine.ask.wire import decode_plan_call,plan_tools
    run,ports,_,_=fixture(monkeypatch,[call('catalogue_search',{'lookups':[{'text':'passengers','kind':'metric'}]}),submit()])
    monkeypatch.setattr(planning,'plan_tools',plan_tools)
    monkeypatch.setattr(planning,'decode_plan_call',decode_plan_call)
    with pytest.raises(TurnFailure) as error: asyncio.run(run())
    assert error.value.code=='INVALID_MODEL_OUTPUT' and not ports.compiles


def test_safe_host_repair_is_recompiled_and_disclosed_with_checked_alternative(monkeypatch):
    proposals=[submit(ASK|{'steps':[{'op':'select_point','period':year}]}) for year in ('2010','2011','2012')]
    run,ports,turn,_=fixture(monkeypatch,[call('catalogue_search'),*proposals],reject=3,safe=True)
    outcome=asyncio.run(run())
    assert outcome.frozen is not None and not outcome.options
    assumption=outcome.frozen.pipeline.ask['assumptions'][-1]
    assert assumption['material'] and 'Rank countries' in assumption['text']
    assert assumption['alternative']=={'steps':[]}
    assert len(ports.compiles)==6 and turn.repairs==2


def test_held_country_alternatives_require_explicit_question_not_silent_submission(monkeypatch):
    from railway_engine.ask.compile import compile_ask
    from railway_engine.ask.catalogue import ReferenceData
    from tests.engine.AP.fixtures import ask,snapshot,TERRITORIES
    value=ask();value['geos']=[{'id':'AU','from':{'heard':'Australia'}}]
    patches=[{'geos':[{'id':geo,'from':{'context':'catalogue.alternative'}}]} for geo in ('AT','HU')]
    silent=deepcopy(value);silent.update(patches[0])
    replies=[call('catalogue_search'),submit(silent),call('ask_user',dict(question='Choose a held country.',
        base_ask=value,options=[dict(id=geo,label=geo,patch=patch) for geo,patch in zip(('AT','HU'),patches)]))]
    run,ports,turn,observation=fixture(monkeypatch,replies,question='passengers in Australia 2010-2015')
    ports.lookup_result={'results':[dict(text='countries',kind='geo',candidates=[dict(id=geo,held=True) for geo in ('AT','HU')])]}
    async def actual(ctx,proposed,**kwargs):
        pipeline=compile_ask(proposed,snapshot(),reference=ReferenceData(territories=TERRITORIES),**kwargs)
        return SimpleNamespace(pipeline=pipeline)
    ports.preview_statistics=actual
    outcome=asyncio.run(run())
    assert outcome.frozen is None and len(outcome.options)==2
    assert observation.record['compile_attempts'][0]['accepted'] is False
    assert 'P-ENT-1' in observation.record['compile_attempts'][0]['violations']
    assert outcome.compile_context['trusted_context']['catalogue.alternative']==['AT','HU']
    assert turn.repairs==1


@pytest.mark.parametrize('terminal',['ask_user','decline'])
def test_choice_display_cannot_publish_model_written_measurements(monkeypatch,terminal):
    poison='The measured value is 999999.'
    patches=[{'steps':[]},{'steps':[{'op':'rank','order':'desc'}]}]
    args=(dict(question=poison,base_ask=ASK,options=[dict(id=str(i),label=poison,patch=patch) for i,patch in enumerate(patches)])
          if terminal=='ask_user' else dict(reason=poison,alternatives=[dict(label=poison,ask=ASK)]))
    run,_,_,_=fixture(monkeypatch,[call('catalogue_search'),call(terminal,args)])
    outcome=asyncio.run(run())
    assert '999999' not in outcome.question
    assert all(option['label']=='Use: Checked fixture reading' for option in outcome.options)
