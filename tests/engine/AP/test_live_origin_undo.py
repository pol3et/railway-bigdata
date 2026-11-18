"""Regression for live Russian planning: every correction is reversible."""
from types import SimpleNamespace
from uuid import UUID

import pytest

from railway_engine.ask.compile import compile_ask, apply_patch, CompileError
from railway_engine.ask.wire import encode_patch, decode_plan_call
from railway_engine.calculations.contracts import validator
from railway_engine.runtime.loop.observation import ObservationBuilder
from tests.engine.AP.fixtures import ask, snapshot


def test_metric_and_highlight_interpretations_have_real_undo_or_compiled_recovery():
    value = ask(2)
    value['measures'][0]['from'] = {'heard': 'пассажиро-километры'}
    value['highlight'][0]['from'] = {'heard': 'Австрии'}
    value['geo_set']['from'] = {'heard': 'всеми странами'}
    question = 'пассажиро-километры в Австрии в 2025 году по сравнению со всеми странами'
    pipeline = compile_ask(value, snapshot(), question=question)
    corrections = {c['id']: c for c in pipeline.corrections}
    assert corrections['AT']['undo'] == {'highlight': []}
    metric = corrections['rail.passenger_km']
    assert metric['undo'] == {'measures': []}
    assert metric['validation'] == 'needs_question'
    assert len(metric['recovery_options']) >= 2
    assert all(option['pipeline_sha256'] for option in metric['recovery_options'])


def test_required_measure_undo_is_a_valid_recovery_patch_but_never_an_executable_ask():
    value=ask(2)
    value['measures'][0]['from']={'heard':'passenger distance'}
    pipeline=compile_ask(value,snapshot(),question='passenger distance in AT in 2025 in all countries')
    observation=ObservationBuilder(str(UUID(int=1)),SimpleNamespace(),heard='passenger distance')
    observation.compiled(pipeline)
    validator('schema/agentic-observation.schema.json').validate(observation.record)
    patch={'measures':[]}
    wire=encode_patch(patch)
    assert decode_plan_call('submit_plan',dict(ask=None,patch=wire,base_ref={'ask_id':str(UUID(int=2)),'version':1}))['patch']==patch
    with pytest.raises(CompileError,match='ASK_SCHEMA'):
        compile_ask(apply_patch(value,patch),snapshot(),question='passenger distance in AT in 2025 in all countries')
