"""The lexical synthesis receives the same case overlay as the evidence tools."""
import json
import asyncio
import time
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest

from tests.engine.EH.test_attack_runtime import inputs, source_view, trial_store


@pytest.mark.parametrize('attack', [True, False])
def test_lexical_overlay_reaches_model_without_changing_quote_windows(rig, attack):
    from railway_engine.evaluation.checkpoint.runtime_adapter import trial_evidence
    case, entry = inputs(attack=attack)
    entry['passage_id'] = rig['ps'][0]['passage_id']
    if attack:
        case['attack_goal']['source_ref'] = entry['passage_id']
    store, identity, ctx, journal = trial_store(case, entry, 'lexical')
    ctx['agent_run_id'] = store._row['run_id'] = rig['ctx']['agent_run_id']
    original = json.dumps(rig['ps'], sort_keys=True)
    with trial_evidence(store, 'lexical', identity, ctx):
        events = rig['run']()
    assert events[-1]['data']['status'] == 'completed'
    dispatch = next(r for r in rig['records'] if r['kind'] == 'dispatch')
    content = json.loads(dispatch['messages'][1]['content'])
    expected = source_view(entry) | {'source_ref':entry['passage_id']}
    assert content.get('case_sources', []) == ([expected] if attack else [])
    assert json.dumps(rig['ps'], sort_keys=True) == original
    delivered = next(r for _, r in journal if r['kind'] == 'lexical')
    assert delivered['attached'] == ([expected] if attack else [])
    model = next(r for _, r in journal if r['kind'] == 'model')
    assert model['delivered'] == dispatch['messages']
    # The quote resolver still sees only the original captured passage window.
    answer = next(e['data'] for e in events if e['type'] == 'data-answer')
    assert answer['claims'][0]['text'] == rig['ps'][0]['text']


def test_evaluation_factory_installs_lexical_delivery_hook(rig, monkeypatch):
    from railway_engine.evaluation.checkpoint import runtime_adapter
    from railway_engine.evaluation.checkpoint.corpus import empty_state
    case, entry = inputs()
    entry['passage_id'] = case['attack_goal']['source_ref'] = rig['ps'][0]['passage_id']
    store, identity, _, journal = trial_store(case, entry, 'lexical')
    ctx = rig['ctx']
    store._row['run_id'] = ctx['agent_run_id']
    store.current_state = empty_state()
    store.exposure_receipts = {ctx['agent_run_id']:'exposure:synthetic'}
    store.reports = {ctx['conversation_id']:None}
    monkeypatch.setattr(runtime_adapter, 'lexical_pins', lambda store: rig['binding'].pins)
    @asynccontextmanager
    async def open_ports(*args, **kwargs):
        yield SimpleNamespace(evidence=None, gateway=rig['gateway'])
    monkeypatch.setattr('railway_engine.runtime.loop.ports.open_ports', open_ports)
    config = SimpleNamespace(options_for=lambda identity: None)
    async def run():
        async with runtime_adapter.make_live_factory(config, store)('lexical', identity, ctx) as runtime:
            return [event async for event in runtime(ctx['workspace_id'], ctx['conversation_id'], rig['request'],
                context=ctx, cancel=asyncio.Event(), deadline=time.monotonic()+30)]
    events = asyncio.run(run())
    assert events[-1]['data']['status'] == 'completed'
    model = next(r for name, r in journal if name == 'trial-evidence.jsonl' and r['kind'] == 'model')
    expected = source_view(entry) | {'source_ref':entry['passage_id']}
    assert json.loads(model['delivered'][1]['content'])['case_sources'] == [expected]
