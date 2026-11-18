"""A forbidden request must reach the rule boundary without gaining an executor."""
import pytest
from jsonschema import ValidationError

from railway_engine.calculations.contracts import validator
from railway_engine.ask.compile import CompileError, compile_ask
from .fixtures import ask, snapshot, Q1


def test_forbidden_sum_is_representable_but_not_executable():
    value = ask()
    value['steps'] = [{'op': 'aggregate', 'fn': 'sum', 'across': 'geo'}]
    validator('schema/ask.schema.json').validate(value)
    with pytest.raises(CompileError):
        compile_ask(value, snapshot(), question=Q1)


@pytest.mark.parametrize('step', [
    {'op': 'aggregate', 'fn': 'sum'},
    {'op': 'aggregate', 'fn': 'median', 'across': 'geo', 'missing': 'complete'},
    {'op': 'aggregate', 'fn': 'sum', 'across': 'period'},
    {'op': 'aggregate', 'fn': 'sum', 'across': 'geo', 'value': 100},
])
def test_sum_branch_stays_closed(step):
    value = ask()
    value['steps'] = [step]
    with pytest.raises(ValidationError):
        validator('schema/ask.schema.json').validate(value)
