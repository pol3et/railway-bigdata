"""Synthetic cases only; these fixtures are never course quality evidence."""
from copy import deepcopy
import importlib.util
from pathlib import Path
import pytest
from railway_engine.review import digest

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('ea_eh_fixture', ROOT/'tests/engine/EH/conftest.py')
helpers = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helpers)

@pytest.fixture
def truth():
    return helpers.case()

@pytest.fixture
def suite(truth):
    from railway_engine.evaluation.checkpoint.corpus import empty_state
    state = empty_state()
    corpus = dict(schema_version='railway-eval-corpus-v1',source_asof='2026-11-16T00:00:00Z',
                  system_asof='2026-11-16T00:00:00Z',entries=[],catalogue_ids=[])
    truth.update(corpus_sha256=digest(corpus), start_state_sha256=digest(state))
    from railway_engine.evaluation.checkpoint.comparison_scope import declare_scope
    return declare_scope(dict(experiment_id='synthetic-ea',cases=[truth],corpus=corpus,start_state=state,
                arms=[dict(id=a,model='synthetic',config={'live':False}) for a in ('lexical','bounded','engine')],repeats=3))

@pytest.fixture
def manifest(suite):
    from railway_engine.evaluation.checkpoint.freeze import build_manifest
    return build_manifest(suite, model_identity={'profile':'course','model_id':'Qwen-synthetic'},
        qualification_sha256='a'*64, capabilities={a['id']:{suite['cases'][0]['case_id']:False} for a in suite['arms']})
