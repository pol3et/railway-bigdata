"""Reviewed exact unit scale registry; the model never supplies a factor."""
import json
from pathlib import Path
from .errors import CalculationError

PATH = Path(__file__).resolve().parents[3]/'config/calculations/unit-scales.json'
UNITS = json.loads(PATH.read_text())['units']


def target(semantics, unit):
    source = UNITS.get(semantics['unit_code'])
    result = UNITS.get(unit)
    if (source is None or result is None or source['dimension'] != result['dimension']
            or semantics['unit_dimension'] != source['dimension']
            or str(semantics['scale_to_base']) != source['scale']):
        raise CalculationError('P-UNIT-1', 'Unit conversion needs reviewed compatible native scales.')
    return result


def factor(source_scale, unit):
    from decimal import Decimal, localcontext
    with localcontext() as context:
        context.prec=30
        return format(Decimal(source_scale)/Decimal(UNITS[unit]['scale']),'f')
