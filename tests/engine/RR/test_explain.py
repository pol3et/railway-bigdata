"""The historical trigger corpus is retained as data, never executable routing."""
import importlib.util
import json
from pathlib import Path


def test_explanation_predicate_is_deleted_and_corpus_is_retained():
    assert importlib.util.find_spec('railway_engine.runtime.routing.explain') is None
    cases=[json.loads(line) for line in Path(__file__).with_name('explain_trigger.jsonl').read_text().splitlines()]
    assert cases and all(isinstance(case['text'],str) and isinstance(case['explain'],bool) for case in cases)
    # Live routing quality is measured by the owner; these labels alone do not
    # establish that a model routes any of the cases correctly.
