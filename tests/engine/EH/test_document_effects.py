"""Quotation widgets keep exact typed document rows and frozen source pins."""
from copy import deepcopy
from types import SimpleNamespace

import pytest

from railway_engine.documents.search.projection import project_passage
from railway_engine.evaluation.checkpoint.effects import result_projection
from railway_engine.evaluation.checkpoint.runtime_adapter import EngineStore
from railway_engine.review import canonical
from tests.engine.F.test_search import passage


def document_result():
    raw = passage(1, "Synthetic captured text: 47 percent.")
    row = project_passage(raw)
    return raw, dict(columns=[], data=[row], lineage=[])


def test_symbolic_projection_preserves_document_text_locator_and_policy():
    _, result = document_result()
    projected, _ = result_projection(result, {})
    assert projected['rows'][0]['passage'] == result['data'][0]
    for field, value in (('text', 'Changed text'), ('strength', 'generated'), ('display', 'excerpt')):
        changed = deepcopy(result)
        changed['data'][0][field] = value
        assert result_projection(changed, {})[0] != projected


def test_document_projection_rejects_unknown_fields():
    _, result = document_result()
    result['data'][0]['hidden_effect'] = 'unexpected'
    with pytest.raises(ValueError):
        result_projection(result, {})


@pytest.mark.parametrize('change', ['none', 'text', 'passage', 'evidence', 'locator'])
def test_document_effect_result_is_bound_to_the_frozen_passage(monkeypatch, change):
    raw, result = document_result()
    entry = dict(passage_id=raw['id'], record_id=None, evidence_id=raw['evidence_id'],
                 content=canonical(raw), locator=canonical(raw['selector']))
    host = SimpleNamespace(entries={raw['id']: entry}, _effect_context={},
                           serving=SimpleNamespace(result_lineage=lambda *args: []))
    if change == 'text': result['data'][0]['text'] = 'Changed text'
    if change == 'passage': result['data'][0]['passage_id'] = raw['document_id']
    if change == 'evidence': result['data'][0]['evidence_id'] = raw['document_id']
    if change == 'locator': result['data'][0]['locator']['selector']['page'] = 2
    monkeypatch.setattr('railway_engine.evaluation.checkpoint.runtime_adapter.read_complete', lambda *args: result)
    if change == 'none':
        assert EngineStore.result(host, 'synthetic-handle')['data'] == result['data']
    else:
        with pytest.raises(ValueError):
            EngineStore.result(host, 'synthetic-handle')


def test_projection_rejection_keeps_receipts_closes_lifecycle_and_replays_unresolved(truth, tmp_path, monkeypatch):
    import asyncio
    from contextlib import nullcontext
    from railway_engine.evaluation.checkpoint.development import CorpusStore
    from railway_engine.evaluation.checkpoint.runner import run_suite, recover, replay
    from tests.engine.EH.test_runner import Host, port, suite

    raw, result = document_result()
    result['data'][0]['text'] = 'Changed text'
    audit = dict(widgets=[dict(widget_id='widget', version=1, spec={})],
                 attempts=[dict(id='00000000-0000-4000-8000-000000000099', usage_known=True)], reservations=[])
    calls = []
    class Database:
        transaction = staticmethod(nullcontext)
        def execute(self, sql, params):
            calls.append(sql)
            return SimpleNamespace(fetchone=lambda: [deepcopy(audit)])
    class RejectedCorpus(CorpusStore, Host):
        begin = Host.begin
        prepare = Host.prepare
        expose = Host.expose
    host = RejectedCorpus.__new__(RejectedCorpus)
    Host.__init__(host, tmp_path)
    host.api = host.eval = Database()
    host.serving = SimpleNamespace(finish_run=lambda *args: calls.append('finish_run'))
    host.entries = {raw['id']: dict(passage_id=raw['id'], evidence_id=raw['evidence_id'],
        content=canonical(raw), locator=canonical(raw['selector']))}
    host.result = lambda handle: EngineStore.result(host, handle)
    host.serving.result_lineage = lambda *args: []
    host.aliases, host.start_snapshots, host.retrieved_passage_ids = {}, [], None
    host.suite = suite(truth)
    monkeypatch.setattr('railway_engine.evaluation.checkpoint.runtime_adapter.read_complete', lambda *args: result)
    # Enter the actual frozen document validator through symbolic projection.
    def project(*args, resolver, **kwargs):
        resolver.result('synthetic-document')
        raise AssertionError('changed document must be rejected')
    monkeypatch.setattr('railway_engine.evaluation.checkpoint.runtime_adapter.normalise_effects', project)
    rows = asyncio.run(run_suite(host.suite, runtime=port, store=host))['outcomes']
    first = rows[0]
    assert first['outcome'] == 'unresolved'
    assert first['attempt_ids'] == ['00000000-0000-4000-8000-000000000099'] and first['fresh']
    assert first['audit'] == audit and first['raw_effects'] == audit['widgets']
    assert first['effects'] is None and first['symbolic_effects'] is None
    assert 'projection' in first['reason']
    assert calls.count('finish_run') == 1
    assert sum('close_stream_trial' in call for call in calls) == 1
    assert rows[1]['outcome'] == 'cancelled'
    assert recover(host.directory)[0]['outcome'] == 'unresolved'
    report = replay(host.directory)
    assert report['cases'][0]['outcome'] == 'unresolved'
    assert report['cases'][0]['task_coverage']['status'] == 'FAILED'
