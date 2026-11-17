"""Closed checks over typed compiler facts, never question text or imports."""
from types import MappingProxyType

from .types import Finding, RuleContext


def ids_exist(context: RuleContext, params):
    return [Finding(issue.path, issue.detail) for issue in context.invalid_ids]


def entity_origins(context: RuleContext, params):
    return [Finding(issue.path, issue.detail) for issue in context.invalid_origins]


def no_not_held_collision(context: RuleContext, params):
    return [Finding(c.path, f'{c.label} is not held; {c.chosen_id} is a different territory.',
                    dict(chosen_id=c.chosen_id, not_held_id=c.not_held_id, label=c.label))
            for c in context.collisions]


def periods_held(context: RuleContext, params):
    findings = []
    for coverage in context.periods:
        held = set(coverage.held)
        missing = [period for period in coverage.requested if period not in held]
        if missing:
            findings.append(Finding(coverage.path, 'Requested periods are outside binding coverage.',
                                    dict(requested=list(coverage.requested), held=list(coverage.held), missing=missing)))
    return findings


def missing_values(context: RuleContext, params):
    return [Finding(cell.path, 'The requested cell is empty: ' + cell.reason,
                    dict(geo=cell.geo, period=cell.period, reason=cell.reason))
            for cell in context.missing_cells]


def bounded_size(context: RuleContext, params):
    return [Finding(path, f'Requested size {actual} exceeds limit {limit}.', dict(actual=actual, limit=limit))
            for path, actual, limit in (
                ('/geos', len(set(context.geos)), params['max_geos']),
                ('/steps', context.step_count, params['max_steps']),
                ('/cells', context.cell_count, params['max_cells']))
            if actual > limit]


def aggregates_apart(context: RuleContext, params):
    aggregate_ids = set(context.aggregate_geos)
    aggregates = [geo for geo in context.geos if geo in aggregate_ids]
    if not context.compares_countries or not aggregates:
        return []
    return [Finding('/geos', 'Publisher aggregates cannot participate in country comparisons.',
                    dict(aggregates=aggregates))]


CHECKS = MappingProxyType(dict(
    ids_exist=ids_exist,
    entity_origins=entity_origins,
    no_not_held_collision=no_not_held_collision,
    periods_held=periods_held,
    missing_values=missing_values,
    bounded_size=bounded_size,
    aggregates_apart=aggregates_apart,
))

# Repair names are requests to the compiler. Only the compiler may expose a
# resulting patch after compiling it and checking its data coverage.
REPAIRS = frozenset({
    'choose_catalogue_id', 'cite_or_drop_entity', 'drop_not_held', 'ask_entity',
    'clamp_period', 'common_period', 'drop_missing_geos', 'top_n', 'named_set',
    'move_aggregates_to_reference',
})
SAFE_REPAIRS = frozenset({'clamp_period', 'move_aggregates_to_reference'})


def validate_parameters(name, params):
    if name not in CHECKS:
        raise ValueError('Unknown rule check: ' + name)
    if name != 'bounded_size':
        if params:
            raise ValueError('Unknown rule parameters: ' + name)
        return
    caps = dict(max_geos=40, max_steps=6, max_cells=10000)
    if set(params) != set(caps):
        raise ValueError('Size rule requires exactly max_geos, max_steps and max_cells')
    for key, cap in caps.items():
        if type(params[key]) is not int or not 1 <= params[key] <= cap:
            raise ValueError('Rule parameter exceeds structural cap: ' + key)
