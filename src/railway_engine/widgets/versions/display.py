"""Closed, derived display strings. Model prose never becomes an annotation."""
from railway_engine.calculations import CalculationError

STATUS_TEXT={
    'estimated':'Estimated values are marked.',
    'provisional':'Provisional values are marked.',
    'break':'Breaks in the series are marked.',
    'partial':'Partial coverage is marked.',
    'missing':'Missing observations are marked.',
}

def annotation_text(args):
    if args['kind']!='status_callout':
        raise CalculationError('UNSUPPORTED_FEATURE','Unbound notes and reference lines are not available in this version.')
    return STATUS_TEXT.get(args['status'],'')
