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
