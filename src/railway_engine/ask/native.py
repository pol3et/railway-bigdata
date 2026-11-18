"""Native column metadata, checked against the accepted binding and series."""
from copy import deepcopy
from decimal import Decimal


def native_semantics(cat, binding):
    sem = deepcopy(cat.semantics[binding['semantics_id']])
    if binding['conversion_scale'] == '1' and binding['conversion_offset'] == '0':
        return sem
    from .compile import CompileError
    units = {(s.get('unit_code'), str(s.get('unit_multiplier'))) for s in cat._series(binding)}
    if len(units) != 1 or binding['conversion_offset'] != '0':
        raise CompileError('NATIVE_UNIT_UNAVAILABLE')
    unit, scale = next(iter(units))
    if unit is None or scale == 'None' or unit != binding['native_filter'].get('unit'):
        raise CompileError('NATIVE_UNIT_UNAVAILABLE')
    if Decimal(scale) != Decimal(sem['scale_to_base']) * Decimal(binding['conversion_scale']):
        raise CompileError('NATIVE_UNIT_DIFFERS')
    # Only metadata is resolved. Observation values are never multiplied.
    sem.update(unit_code=unit, scale_to_base=scale)
    return sem
