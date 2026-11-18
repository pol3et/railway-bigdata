"""Regression for live Russian planning: every correction is reversible."""
from types import SimpleNamespace
from uuid import UUID
import asyncio
from copy import deepcopy

import pytest
from jsonschema import ValidationError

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


def test_store_accepts_nonexecuting_measure_undo_only_with_valid_recovery_asks():
    from railway_engine.api.stream.ask_store import validate_publish, AskStore
    from railway_engine.runtime.loop.offers import build_offers
    value=ask(2);value['measures'][0]['from']={'heard':'passenger distance'}
    question='passenger distance in AT in 2025 in all countries'
    pipeline=compile_ask(value,snapshot(),question=question)
    async def preview(value):
        return SimpleNamespace(pipeline=compile_ask(value,snapshot(),question=question))
    offers=[o['stored'] for o in asyncio.run(build_offers(pipeline,preview))]
    context=dict(question=question,trusted_context={})
    validate_publish(pipeline,context,offers)
    undo=next(o for o in offers if o['validation']=='needs_question')
    record=dict(ask=value,offers=offers,current_version=1,version=1,receipt=None)
    patched=AskStore(None)._apply(record,undo['patch_id'])
    assert patched['measures']==[] and value['measures']
    replay=dict(record,receipt={'patch_id':undo['patch_id'],'patched_ask':patched})
    assert AskStore(None)._apply(replay,undo['patch_id'])==patched
    executable=deepcopy(undo);executable.update(validation='compiled',proof=[dict(undo['proof'][0],patch=undo['patch'])])
    with pytest.raises(ValidationError):
        validate_publish(pipeline,context,[executable])
    bad_recovery=deepcopy(undo);bad_recovery['proof'][0]['patch']={'measures':[]}
    with pytest.raises(ValidationError):
        validate_publish(pipeline,context,[bad_recovery])
