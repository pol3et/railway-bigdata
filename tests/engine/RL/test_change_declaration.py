"""A valid catalogue unit can still be invalid for a typed growth output."""
from copy import deepcopy

import pytest

from railway_engine.ask.compile import CompileError
from railway_engine.ask.requirements import check_declaration, retain_requested
from .intent_fixtures import requirement


@pytest.mark.parametrize('operation', ['change.pct', 'cagr'])
def test_native_unit_is_not_a_valid_growth_output_declaration(operation):
    req = requirement(operation, geos=['HU', 'AT'], start='2010', end='2014', unit='MIO_PKM')
    with pytest.raises(CompileError) as error:
        check_declaration({'requested': [req]}, {'MIO_PKM', 'percent'})
    assert error.value.feedback['missing'][0]['invalid_fields'] == ['unit']


def test_recorded_invalid_operation_and_output_unit_can_be_repaired_together():
    original = [requirement('percent', geos=['HU', 'AT'], start='2010', end='2014', unit='MIO_PKM')]
    repair = deepcopy(original)
    repair[0].update(operation='change.pct', unit='percent', geos=[], end='2020')
    retained = retain_requested(original, repair, {'MIO_PKM', 'percent'})
    assert retained[0] == original[0] | {'operation': 'change.pct', 'unit': 'percent'}
    check_declaration({'requested': retained}, {'MIO_PKM', 'percent'})
    assert original[0]['unit'] == 'MIO_PKM'


def test_valid_output_unit_cannot_be_replaced_or_erased_during_repair():
    original = [requirement('change.pct', unit='percent')]
    for unit in ('MIO_PKM', None):
        repair = deepcopy(original)
        repair[0]['unit'] = unit
        assert retain_requested(original, repair, {'MIO_PKM', 'percent'}) == original
