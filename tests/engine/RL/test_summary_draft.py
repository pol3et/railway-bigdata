"""Final narration selects checked facts; it cannot author quantities."""
import asyncio
from copy import deepcopy
from types import SimpleNamespace
import time

import pytest

from railway_engine.api.stream.display import resolve_display
from railway_engine.runtime.loop.publication import answer_projection
from railway_engine.runtime.loop.turn_state import TurnState, BudgetedPorts
from tests.engine.RL.test_agentic_answer import result


def fixture():
    source = result()
    pipeline = SimpleNamespace(highlight=(), not_applied=(), coverage=dict(expected=2, observed=1, missing=[]))
    answer, _ = answer_projection(pipeline, [source], [], status='partial')
    return answer, source


@pytest.mark.parametrize('text', ['42', 'two', 'twice', 'higher', 'million', '2015', 'lower'])
def test_summary_rejects_model_written_quantities(text):
    from railway_engine.runtime.loop.summary import summary_facts, default_draft, resolve_summary
    answer, source = fixture()
    facts = summary_facts(answer, [source])
    draft = default_draft(facts)
    draft['sentences'][0]['segments'][1]['text'] = text
    with pytest.raises(ValueError):
        resolve_summary(draft, facts)


@pytest.mark.parametrize('damage', ['foreign_fact', 'swapped_reference', 'extra_sentence'])
def test_summary_rejects_unsupported_references_and_length(damage):
    from railway_engine.runtime.loop.summary import summary_facts, default_draft, resolve_summary
    answer, source = fixture()
    facts = summary_facts(answer, [source]); draft = default_draft(facts)
    if damage == 'foreign_fact': draft['sentences'][0]['fact_id'] = 'foreign'
    elif damage == 'swapped_reference': draft['sentences'][0]['segments'][0]['ref'] = 'unit'
    else: draft['sentences'] = draft['sentences'][:1] * 4
    with pytest.raises(ValueError): resolve_summary(draft, facts)


@pytest.mark.parametrize('mode', ['failure', 'invalid', 'budget', 'chip', 'success'])
def test_summary_fallback_and_model_free_chips(mode):
    from railway_engine.runtime.loop.summary import summarize, summary_facts, default_draft
    answer, source = fixture(); calls = []
    async def complete(messages, tools, ctx, step, **kwargs):
        calls.append((messages, tools, kwargs))
        assert kwargs['phase'] == 'final' and kwargs['tool_choice'] == 'summary_draft'
        assert tools[0]['strict'] is True
        assert '100' not in messages[-1]['content']  # Values stay outside model input.
        if mode == 'failure': raise RuntimeError('scripted outage')
        draft = default_draft(summary_facts(answer, [source]))
        if mode == 'invalid': draft['sentences'][0]['segments'][1]['text'] = 'twice'
        return dict(cost={'settled': 0}, tool_call=dict(name='summary_draft', arguments=draft))
    turn = TurnState(deadline=time.monotonic()+45, cancel=asyncio.Event())
    if mode == 'budget': turn.model_limit = 0
    ports = BudgetedPorts(SimpleNamespace(complete=complete, check=lambda reserve=0: None), turn)
    summary = asyncio.run(summarize(ports, {}, answer, [source], turn=turn, chip=mode == 'chip'))
    assert summary['version'] == 'statistics-summary/2'
    assert summary['source'] == ('model' if mode == 'success' else 'fallback')
    assert len(calls) == (0 if mode in ('budget', 'chip') else 1)
    assert 1 <= len(summary['sentences']) <= 3
    assert {'value_ref', 'citation_ref'} <= {s['kind'] for row in summary['sentences'] for s in row['segments']}
    answer['summary'] = summary
    assert resolve_display(answer, lambda _: source)['summary'] == summary
    damaged = deepcopy(answer); damaged['summary']['sentences'][0]['segments'][0]['text'] = 'Forged subject'
    with pytest.raises(ValueError): resolve_display(damaged, lambda _: source)


def test_legacy_saved_answer_still_resolves_without_summary():
    answer, source = fixture()
    assert resolve_display(answer, lambda _: source)['version'] == 'statistics-display/1'


def test_final_call_has_a_reserved_slot_inside_six_calls():
    from railway_engine.runtime.loop.ports import TurnFailure
    turn = TurnState(deadline=time.monotonic()+45, cancel=asyncio.Event())
    turn.reserve_summary()
    for _ in range(5): turn.model('plan')
    with pytest.raises(TurnFailure): turn.model('plan')
    turn.model('final')
    assert len(turn.models) == 6


def test_new_endpoint_summary_retains_both_checked_changes_without_rejecting_old_summaries():
    from uuid import UUID
    from railway_engine.runtime.loop.summary import summary_facts, default_draft, resolve_summary
    def endpoint(field, value, unit, ident):
        r=result()
        r['handle']=str(UUID(int=ident))
        r['data']=r['data'][:1]
        row=r['data'][0]
        cell=deepcopy(row['cells']['value']); cell['value']=value
        row['cells']={field:cell}
        row['values']={'geo':'AT','period':'2025',field:value}
        r['columns']=[c for c in r['columns'] if c['name'] in ('geo','period')]
        r['columns'].append(dict(name=field,data_type='decimal',unit_code=unit))
        r['render_tables']['source_metadata']['value_field']=field
        r['render_tables']['calculation']=dict(operation='summary',
            parameters={'from':'2020','to':'2025'}, operands=[dict(binding_version_id='binding',
             measure=dict(label='Rail passengers',decimals=1,timing='point'))])
        return r
    sources=[endpoint('difference','-20','THS_PAS',10),endpoint('percent_change','-10','percent',11)]
    pipeline=SimpleNamespace(highlight=(),not_applied=(),coverage=dict(expected=2,observed=2,missing=[]))
    answer,_=answer_projection(pipeline,sources,[],status='completed')
    current=summary_facts(answer,sources,require_endpoint_pair=True)
    assert sum(f.get('required_comparison',False) for f in current.values())==2
    full=default_draft(current)
    assert len(resolve_summary(full,current))==2
    omitted=deepcopy(full); omitted['sentences']=omitted['sentences'][:1]
    with pytest.raises(ValueError,match='retain'):
        resolve_summary(omitted,current)
    # Existing persisted summaries must remain readable without new obligations.
    assert len(resolve_summary(omitted,summary_facts(answer,sources)))==1


def test_optional_narrator_has_bounded_candidates_including_required_and_default_facts():
    from railway_engine.runtime.loop.summary import narration_candidates, default_draft, qualification_facts
    base=qualification_facts()['checked-fact']
    facts={}
    for i in range(60):
        ident=f'fact-{i}'
        f=deepcopy(base);f['id']=ident;f['values']['subject']=f'Country {i}'
        facts[ident]=f
    facts['fact-59']['required_comparison']=True
    facts['fact-57']['required_comparison']=True
    candidates=narration_candidates(facts)
    assert len(candidates)==12 and len(facts)==60
    assert {'fact-59','fact-57'}<=set(candidates)
    assert {s['fact_id'] for s in default_draft(facts)['sentences']}<=set(candidates)
    assert all(candidates[k] is facts[k] for k in candidates)
