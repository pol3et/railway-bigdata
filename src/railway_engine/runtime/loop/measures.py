"""Host-owned measure descriptions over checked calculation metadata.

No question or model prose is consumed here. These are display rules; values,
units, output shapes and operand identities come from the executed result.
"""
from decimal import Decimal, ROUND_HALF_UP, localcontext

from railway_engine.contracts.display_labels import GEO_LABELS


def subject(values):
    if 'geo' in values:
        return GEO_LABELS.get(values['geo'], values['geo'])
    if 'geo_left' in values and 'geo_right' in values:
        return ' / '.join(GEO_LABELS.get(values[k], values[k]) for k in ('geo_left', 'geo_right'))
    return values.get('scope', 'Selected countries')


def display_value(value, *, decimals=1):
    """Round the display only, never invent precision beyond the stored value."""
    number = Decimal(value)
    places = min(decimals, max(0, -number.as_tuple().exponent))
    with localcontext() as context:
        context.prec = max(28, len(value)+4)
        rounded = number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    return format(rounded, ',f')


def ordinal_suffix(value):
    number = int(Decimal(value))
    return 'th' if 10 <= number % 100 <= 20 else {1:'st',2:'nd',3:'rd'}.get(number % 10,'th')


def measure(result, field=None):
    extra = result['render_tables']
    field = field or extra['source_metadata']['value_field']
    calc = extra.get('calculation') or {}
    params = calc.get('parameters', {})
    op = calc.get('operation')
    base = extra.get('base_label', extra.get('label', 'Statistics'))
    operands = calc.get('operands', [])
    left = operands[0].get('measure') if operands else None
    if left is None:
        left = dict(label=operands[0].get('label', base) if operands else base, timing='point',
                    decimals=extra.get('display_decimals', 1))
    label = left['label']
    description = dict(label=label, timing='point', decimals=left.get('decimals', 1))
    primary = calc.get('output_shape', {}).get('value_field', extra['source_metadata']['value_field'])
    # Preserved native input fields must not inherit the output's calculation.
    if field != primary and field not in ('rank', 'difference', 'percent_change'):
        return dict(label=base, timing='point', decimals=extra.get('display_decimals', 1))
    if op in ('filter', 'sort', 'select_point', 'rank', 'top_n', 'append'):
        description = dict(left)
        if field == primary:
            return description
    elif op == 'cagr':
        annual = params.get('basis', 'year') == 'year'
        description.update(label=('compound annual growth rate' if annual else 'compound growth rate per period')+' of '+label,
                           timing='span', start=params.get('from'), end=params.get('to'), decimals=1)
    elif op == 'window':
        frequency = calc.get('output_shape', {}).get('frequency', extra['source_metadata'].get('frequency'))
        period = {'A':'year', 'Q':'quarter', 'M':'month'}.get(frequency, 'period')
        size = params.get('size')
        window = f'{size}-{period}' if size is not None else 'rolling'
        description.update(label=f"trailing {window} {params.get('fn', 'calculation')} of {label}", timing='window')
    elif op in ('share', 'ratio', 'geo_difference'):
        def operand(index, side):
            item = operands[index] if len(operands)>index else {}
            name = item.get('measure', {}).get('label', item.get('label', label))
            geo = params.get(side, {}).get('geo')
            return (GEO_LABELS.get(geo, geo)+"'s " if geo else '')+name
        a, b = operand(0,'left'), operand(1,'right')
        description['label'] = {'share':f'share of {a} in {b}', 'ratio':f'ratio of {a} divided by {b}',
                                'geo_difference':f'difference between {a} and {b} (left minus right)'}[op]
        if op in ('share', 'ratio'):
            description['decimals'] = 1 if op == 'share' else 2
        elif len(operands) > 1:
            description['decimals'] = min(description['decimals'], operands[1].get('measure', {}).get('decimals', 1))
    elif op == 'roll_up':
        description['label'] = f"Derived quarterly {params.get('fn', 'sum')} of {label}"
    elif op == 'aggregate':
        axis = 'time' if params.get('across') == 'time' else 'reporting countries'
        description['label'] = f"{params.get('fn', 'summary')} across {axis} of {label}"
        if params.get('fn') == 'count': description['decimals'] = 0
    elif op == 'unit_scale':
        # Storage derives the equivalent precision from checked operand/output
        # scales; converting thousands to millions must retain the input digits.
        description = dict(left, decimals=extra.get('display_decimals', left.get('decimals', 1)))
    if field == 'rank':
        description['label'] = 'rank of '+description['label']
        description['decimals'] = 0
    elif field in ('difference', 'percent_change', 'indexed'):
        description['label'] = {'difference':'change in ', 'percent_change':'percentage change in ', 'indexed':'index of '}[field]+label
        if field in ('percent_change', 'indexed'):
            description['decimals'] = 1
        if params.get('from') and params.get('to'):
            description.update(timing='span', start=params['from'], end=params['to'])
        elif field == 'indexed' and params.get('base_period'):
            description['label'] += f" (base {params['base_period']} = 100)"
    return description


def period_text(description, period):
    if description['timing'] == 'span' and description.get('start') and description.get('end'):
        return f"from {description['start']} to {description['end']}"
    return ('ending in ' if description['timing']=='window' else 'in ')+period
