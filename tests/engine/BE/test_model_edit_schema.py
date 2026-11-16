import pytest
from jsonschema import validate, ValidationError
from tests.engine.W.helpers import rescale


def test_edit_model_cannot_guess_an_unsupported_step_position():
    from railway_engine.runtime.loop.edit import edit_definitions
    schema=next(t['parameters'] for t in edit_definitions() if t['name']=='step_rescale')
    args=rescale('00000000-0000-4000-8000-000000000001')
    validate(args,schema)
    with pytest.raises(ValidationError):validate(args|{'position':'1'},schema)
    with pytest.raises(ValidationError):validate(args|{'show':False},schema)
