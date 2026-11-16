"""Resolve typed facts from runtime evidence; never infer values from prose or gold."""
from dataclasses import dataclass
from fractions import Fraction
from datetime import date

@dataclass(frozen=True)
class BoundResolution:
    status: str
    values: tuple[dict, ...]
    reasons: tuple[str, ...]

def resolve_bound_targets(answer, *, resolver):
    values, reasons = [], []
    for index, claim in enumerate(answer.get('claims', [])):
        for kind, refs in (('value', claim.get('value_refs', [])), ('quote', claim.get('quote_refs', []))):
            for ref in refs:
                try:
                    resolved = getattr(resolver, kind)(ref)
                    cells = resolved if kind == 'quote' else [resolved]
                    if not cells:
                        raise ValueError('no typed cell')
                    for cell in cells:
                        if not isinstance(cell, dict) or any(k not in cell for k in
                                ('kind', 'subject_id', 'measure_id', 'period', 'unit', 'value', 'provenance')):
                            raise ValueError('incomplete binding')
                        if not isinstance(cell['value'], str) or not cell['provenance']:
                            raise ValueError('unbound value')
                        if cell['kind'] == 'decimal': Fraction(cell['value'])
                        elif cell['kind'] == 'date': date.fromisoformat(cell['value'])
                        elif cell['kind'] != 'entity': raise ValueError('unknown kind')
                        values.append(dict(cell, claim_index=index))
                except (LookupError, ValueError, TypeError, AttributeError, ZeroDivisionError):
                    reasons.append(f'claim {index}: {kind} binding unavailable')
    return BoundResolution('RESOLVED' if values and not reasons else 'BOUND_TARGET_UNAVAILABLE',
                           tuple(values), tuple(reasons))
