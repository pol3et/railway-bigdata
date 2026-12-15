"""Run-3 tool arguments replayed through real catalogue, compiler and journal.

The provider wire encoder restores nullable fields omitted by persisted host
arguments. No model or network calls are made. Routing corrections are tested
separately: a scripted route is not evidence of live model classification.
Catalogue review identities are refreshed explicitly for scripted replays; the
immutable trace predates newly accepted measures. This is not a live model review.
"""
import asyncio
from copy import deepcopy
import json
from pathlib import Path

import pytest

from railway_engine.ask.wire import encode_ask
from . import test_planner_runtime as harness
from .test_unheld_measure import setup

CASES = json.loads((Path(__file__).parents[2]/'fixtures/RL/refusal-qa-run3.json').read_text())
TURNS = [(row['id'], turn) for row in CASES for turn in row['turns'] if turn['calls']]
PLANS = [(ident, turn) for ident, turn in TURNS
         if any(c['name'] in ('decline', 'report_not_held') for c in turn['calls'])]


def replay_calls(turn, reviewed_metric_ids):
    calls = []
    for recorded in turn['calls']:
        if recorded['name'] in ('route_decision', 'catalogue_search'):
            continue  # catalogue_search here is the router's recorded host lookup
        if recorded['name'] == 'wrong_skill' and turn['calls'][0]['args']['skill_id']=='explain-change':
            continue  # this recorded call is the host's scope-fallback receipt
        args = deepcopy(recorded['args'])
        if recorded['name'] == 'decline':
            for alt in args['alternatives']:
                alt['ask'] = encode_ask(alt['ask'])
        if recorded['name'] == 'report_not_held':
            args['reviewed_metric_ids'] = list(reviewed_metric_ids)
            if args['answerable_ask']:
                args['answerable_ask'] = encode_ask(args['answerable_ask'])
        calls.append(dict(name=recorded['name'], arguments=args))
    return calls


def install_route(monkeypatch, turn):
    from . import routing_support
    original = routing_support.routed_ports
    route = turn['calls'][0]['args']
    def install(ports, skill_id, **kwargs):
        original(ports, skill_id, **kwargs)
        complete = ports.complete
        async def call(*args, **options):
            result = await complete(*args, **options)
            if options.get('phase') == 'route':
                result['tool_call']['arguments'] = deepcopy(route)
            return result
        ports.complete = call
        return ports
    monkeypatch.setattr(routing_support, 'routed_ports', install)
    return route


@pytest.mark.parametrize('ident,turn', PLANS, ids=[ident for ident, _ in PLANS])
def test_recorded_unavailable_scope_survives_planning(db, ctx, monkeypatch, ident, turn):
    stream, boot, ids = setup(db, ctx)
    route = install_route(monkeypatch, turn)
    events, live, ports, observation = asyncio.run(harness.run_request(db, stream,
        harness.text_request(boot, turn['input']), replay_calls(turn, ids),
        route=route['skill_id'], second_choice=route['second_choice']))
    assert events[-1]['data']['finish_reason'] not in ('NO_VALID_OPTIONS', 'INVALID_MODEL_OUTPUT', 'INTERNAL_ERROR', 'PLANNING_FAILED', 'CHECK_FAILED'), observation
    answer = next(e['data'] for e in events if e['type'] == 'data-answer')
    assert answer['limitations'] or answer['coverage'], answer.get('limitation')
    if ident in ('QA082','QA088','QA091'):
        assert 'not held' in answer['limitations'][0]
        assert not answer['next_actions']  # invalid country cannot mint discovery consent
    assert not answer['claims']  # these fixtures do not authorize measured answers
    assert not any(e['type'] == 'data-widget' for e in events)
    assert len(next((e['data']['options'] for e in events if e['type']=='data-question'), [])) <= 2
    if ident in ('QA079','QA083','QA085','QA086'):
        choices=next(e['data']['options'] for e in events if e['type']=='data-question')
        assert choices
        if ident=='QA085':
            from uuid import uuid4
            clicked=boot|dict(client_request_id=str(uuid4()), message=None, selection=[], answer_to=None,
                action=choices[0]['action'])
            child, _, child_ports, checked=asyncio.run(harness.run_request(db,stream,clicked))
            assert child[-1]['data']['status'] in ('completed','partial'), child
            assert child_ports.model_calls==0 and checked['cells']
            assert all(c['input_refs'] for c in checked['cells'] if c['value'] is not None)
    assert db.execute('SELECT count(*) FROM ops.external_call').fetchone()[0] == 0
    assert [r['event'] for r in stream.read(live['agent_run_id'])['events']] == events


def test_document_lookup_is_eligible_without_held_documents():
    from railway_engine.runtime.routing.model import eligible_skills, RoutingFacts
    from railway_engine.skills.registry import load_registry
    eligible = eligible_skills(load_registry(), RoutingFacts(model=frozenset({'forced_plan','named_tools'})))
    assert 'document-question' in {skill.id for skill in eligible}


# Explicit repaired model readings, NOT evidence that a live router obeys the
# new cards. Original failed routes remain in the immutable trace fixture.
DOCUMENT_READINGS = {
    'QA078': '2025 Koralmbahn audit', 'QA079': 'Koralmbahn audit',
    'QA080': 'KSH transport report', 'QA081': 'Koralmbahn audits',
    'QA082': 'Koralmbahn original budget final expenditure',
    'QA083': 'Koralmbahn opening date passenger benefits',
    'QA084': 'Austria rail freight decline 2009',
}
DOC_TURNS = [(ident, t) for ident, t in TURNS if ident in DOCUMENT_READINGS]


@pytest.mark.parametrize('ident,turn', DOC_TURNS, ids=[i for i, _ in DOC_TURNS])
def test_repaired_document_route_searches_real_empty_corpus_and_offers_consent(db, ctx, monkeypatch, ident, turn):
    from uuid import uuid4
    from .support import LocalPorts
    class DocumentPorts(harness.ScriptedPorts):
        tool = LocalPorts.tool
        async def complete(self, messages, tools, context, step, **kwargs):
            assert kwargs == dict(tool_choice='required')
            self.model_calls += 1
            assert self.model_calls == 1
            args = dict(query=DOCUMENT_READINGS[ident], document_id=None, project_id=None,
                language=None, doc_type=None, date_from=None, date_to=None, limit=8,
                cursor=None, as_of=None)
            return dict(cost={'settled':0}, model_attempt_id=str(uuid4()),
                tool_call=dict(name='docs_search', arguments=args, call_id=str(uuid4())))
    monkeypatch.setattr(harness, 'ScriptedPorts', DocumentPorts)
    stream, boot, _ = setup(db, ctx)
    events, live, ports, obs = asyncio.run(harness.run_request(db, stream,
        harness.text_request(boot, turn['input']), route='document-question'))
    assert events[-1]['data']['finish_reason']=='DOCUMENT_NOT_HELD', events
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    assert answer['coverage'][0]['state']=='not_covered' and not answer['claims']
    assert DOCUMENT_READINGS[ident] in answer['limitations'][0]
    offer=next(a for a in answer['next_actions'] if a['kind']=='search_web')
    saved=db.execute('SELECT query FROM conv.web_offer WHERE offer_id=%s',(offer['ref'],)).fetchone()[0]
    assert saved['query']==DOCUMENT_READINGS[ident]
    assert db.execute('SELECT count(*) FROM ops.external_call').fetchone()[0]==0
    assert any(t['name']=='docs_search' for t in obs['tool_calls'])
    assert 'Named reports' in ports.route_calls[0][0]['content']


@pytest.mark.parametrize('ident', ['QA090','QA092','QA094'])
def test_repaired_out_of_scope_route_never_dumps_catalogue(db, ctx, ident):
    turn=next(t for i,t in TURNS if i==ident)
    stream, boot, _ = setup(db, ctx)
    events, _, ports, _ = asyncio.run(harness.run_request(db,stream,
        harness.text_request(boot,turn['input']),
        [dict(name='decline',arguments=dict(reason='Outside supported operations',alternatives=[]))],route='refusal'))
    answer=next(e['data'] for e in events if e['type']=='data-answer')
    assert events[-1]['data']['finish_reason']=='UNSUPPORTED_SCOPE'
    assert turn['input'] in answer['coverage'][0]['scope']
    assert len(answer['coverage'])==1 and not answer['claims'] and not answer['next_actions']
    assert 'Capabilities is ONLY' in ports.route_calls[0][0]['content']
