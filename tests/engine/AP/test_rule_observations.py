from copy import deepcopy

import pytest
from jsonschema import ValidationError

from railway_engine.calculations.contracts import validator
from .remaining_fixtures import combined, future, normalized
from .test_safeguards import violations


@pytest.mark.parametrize('fixture', [normalized, future, combined])
def test_rule_diagnostics_and_certificates_fit_the_host_observation(fixture):
    value, question = fixture()
    found = violations(value, question=question)
    check = validator('schema/agentic-observation.schema.json#/$defs/Violation')
    assert found
    for diagnostic in found:
        check.validate(diagnostic)
        for certificate in diagnostic['facts'].get('fix_option_coverage', []):
            bad = deepcopy(diagnostic)
            bad['facts']['fix_option_coverage'][0]['coverage']['observed_cells'] = 'invented'
            with pytest.raises(ValidationError): check.validate(bad)
            assert certificate['coverage']['observed_cells'] > 0


def test_structured_denominator_gaps_remain_typed_and_closed():
    value, question = normalized()
    diagnostic = next(v for v in violations(value, question=question) if v['rule'] == 'P-DEN-1')
    diagnostic['facts']['missing'] = [dict(path='/normalization/denominator',geo='HU',period='2010',reason='zero denominator')]
    check = validator('schema/agentic-observation.schema.json#/$defs/Violation')
    check.validate(diagnostic)
    diagnostic['facts']['missing'][0]['fabricated'] = True
    with pytest.raises(ValidationError): check.validate(diagnostic)
