from copy import deepcopy
import importlib.util
import pytest
from tests.engine.K.test_catalogue_service import catalogue


def helper():
    assert importlib.util.find_spec('railway_engine.runtime.routing.capabilities'), 'Coverage capability helper missing'
    from railway_engine.runtime.routing import capabilities
    return capabilities


def test_help_has_no_host_predicate():
    assert not hasattr(helper(),'is_capability_question')


def test_examples_are_bound_to_observed_native_cells(catalogue):
    h = helper()
    result = h.describe(catalogue.snapshot)
    assert 3 <= len(result['examples']) <= 5
    # Independently match the host's formatted card against accepted native
    # terms/geographies and check its exact single-cell publication coverage.
    for question in result['examples']:
        matches=[]
        for binding in catalogue.bindings.values():
            metric=catalogue._metric(binding['metric_id'])
            aliases=[t['term'] for t in catalogue.terms if t['target_kind']=='metric' and t['target_key']==metric['metric_key']]
            for series in catalogue._series(binding):
                geo=series['dimensions'][binding['dimension_map']['geo']]
                for row in catalogue.snapshot['observations']:
                    if row['series_id']==series['id'] and row['has_value'] and 'partial' not in row.get('cell_flags',[]):
                        if question in [f"{alias} in {geo} in {row['period_key']}" for alias in aliases]:
                            matches.append(catalogue.coverage(binding['binding_key'],[geo],row['period_key'],row['period_key']))
        assert matches and any(m['gap_count']==0 for m in matches)
    assert result['measures']
    assert all(m['definition'] and m['unit'] and m['source'] and m['countries'] for m in result['measures'])


def test_unpublished_or_missing_values_never_advertised(catalogue):
    h = helper()
    snap = deepcopy(catalogue.snapshot)
    snap['observations'] = []
    assert h.describe(snap) == {'measures': [], 'examples': []}


def test_refusal_keeps_reason_and_offers_held_examples(catalogue):
    h = helper()
    text = h.refusal('Unsupported qualifier: bus.', h.describe(catalogue.snapshot))
    assert 'bus' in text and 'Try:' in text


@pytest.mark.parametrize('question,status', [('What can I research?', 'completed')])
def test_help_and_unsupported_turns_precede_numeric_snapshot(db, ctx, monkeypatch, question, status):
    import asyncio
    import time
    from uuid import uuid4
    from tests.engine.RL.support import LocalPorts, Scripted
    from railway_engine.runtime.loop.service import Loop
    from railway_engine.calculations.contracts import validator
    async def no_freeze(*args, **kwargs):
        raise AssertionError('Capability answers must precede the numeric snapshot')
    monkeypatch.setattr(LocalPorts, 'freeze', no_freeze)
    async def run():
        cancel = asyncio.Event()
        model = Scripted()
        deadline = time.monotonic() + 45
        ports = LocalPorts(db, db, db, model, evidence_url='', workspace_url='', cancel=cancel, deadline=deadline)
        message = dict(conversation_id=ctx['conversation_id'], client_request_id=str(uuid4()),
                       message=dict(id=str(uuid4()), text=question), selection=[], answer_to=None, report_id=None)
        from .routing_support import routed_ports
        routed_ports(ports,'capabilities')
        from railway_engine.api.stream.store import Store
        stream=Store(db.info.dsn,db.info.dsn,ctx['workspace_id'],ctx['user_id'])
        boot=stream.bootstrap(dict(client_request_id=str(uuid4()),title='Capabilities route proof'))
        message.update(boot)
        live=stream.admit(message)['context']
        events = [e async for e in Loop(ports).run(live['workspace_id'], live['conversation_id'], message,
                                                context=live, cancel=cancel, deadline=deadline)]
        assert model.calls == 0 and len(ports.route_calls)==1
        for event in events:
            validator('schema/stream.schema.json').validate(event)
        assert events[-1]['data']['status'] == status
        answer = next(e['data'] for e in events if e['type'] == 'data-answer')
        assert answer['answer_type'] == ('coverage' if status == 'completed' else 'refusal') and answer['coverage'] and not answer['claims']
        if status == 'refused':
            assert any('bus' in c['detail'] and 'Try:' in c['detail'] for c in answer['coverage'])
    asyncio.run(run())


def test_examples_skip_partial_cells_and_fall_back_to_prior_period(catalogue):
    h = helper()
    snap = deepcopy(catalogue.snapshot)
    for row in snap['observations']:
        if row['period_key'].startswith('2011'):
            row['cell_flags'] = ['partial']
    examples = h.describe(snap)['examples']
    assert examples and all('2011' not in q for q in examples)


def test_refusal_prefers_the_requested_measure_over_unrelated_freight(catalogue):
    h = helper()
    text = h.refusal('Unsupported qualifier: bus.', h.describe(catalogue.snapshot), 'bus passengers in Austria 2010 to 2011')
    suggestion = text.split('Try: ')[1].split('. Ask')[0]
    assert 'passenger counts' in suggestion or 'passengers' in suggestion
    assert 'freight' not in suggestion and '-Q' not in suggestion
