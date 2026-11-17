"""Closed checks over typed compiler facts, never question text or imports."""
from types import MappingProxyType
from decimal import Decimal, InvalidOperation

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
        # Future tails belong to P-FCST-1 and must never become a safe clamp.
        horizons = [p.last_published for p in context.output_periods
                    if p.source_id == coverage.source_id and p.last_published is not None]
        horizon = min(horizons) if horizons else None
        missing = [period for period in coverage.requested if period not in held
                   and (horizon is None or period <= horizon)]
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


def unit_alignment(context: RuleContext, params):
    findings = []
    for op in context.operations:
        units = set()
        invalid = False
        for operand in op.operands:
            try:
                scale = Decimal(str(operand.scale_to_base))
                valid = scale.is_finite() and scale > 0
            except InvalidOperation:
                valid = False
            if not valid or not operand.unit_code or not operand.unit_dimension:
                invalid = True
            units.add((operand.unit_code, operand.unit_dimension, str(operand.scale_to_base)))
        # No scale-conversion operation is available in this execution surface.
        if invalid or len(units) > 1:
            findings.append(Finding(op.path, 'Operands need one known unit dimension and identical native scale.',
                                    dict(sources=[o.source_id for o in op.operands])))
            break
    return findings


def frequency_alignment(context: RuleContext, params):
    findings = [Finding(i.path, i.detail) for i in context.frequency_issues]
    for op in context.operations:
        frequencies = {o.frequency for o in op.operands}
        if len(frequencies) > 1 or any(f not in ('A', 'Q', 'M') for f in frequencies):
            findings.append(Finding(op.path, 'Operands must share a known frequency.',
                                    dict(frequencies=sorted(str(f) for f in frequencies))))
    return findings


def comparability_alignment(context: RuleContext, params):
    findings = []
    for op in context.operations:
        identities = {(o.metric_version_id, o.publisher_id, o.comparability_class, o.definition)
                      for o in op.operands}
        invalid = any(not o.metric_version_id or not o.publisher_id or not o.comparability_class
                      or len(o.definition) != 4 or any(v is None for v in o.definition)
                      for o in op.operands)
        if invalid or (len(identities) > 1 and not reviewed_ratio_pair(op, context.ratio_pairs)):
            findings.append(Finding(op.path, 'Operands must have one publisher, metric definition and comparability class.',
                                    dict(sources=[o.source_id for o in op.operands])))
            break
    return findings


def reviewed_ratio_pair(operation, pairs):
    """Only reviewed, directional same-table pairs may cross metric classes.

    Admission here does not enable an operation: policy and execution still gate
    ratio. Publisher identity is compared at the frozen catalogue cut.
    """
    if operation.op != 'ratio' or len(operation.operands) != 2:
        return False
    left, right = operation.operands
    if (not left.publisher_id or left.publisher_id != right.publisher_id
            or left.definition != right.definition):
        return False
    return any((left.binding_id, right.binding_id, left.metric_id, right.metric_id,
                left.dataset_id, left.frequency) ==
               (pair.numerator_binding, pair.denominator_binding, pair.numerator_metric,
                pair.denominator_metric, pair.dataset_id, pair.frequency)
               and right.dataset_id == pair.dataset_id and right.frequency == pair.frequency
               for pair in pairs)


def missing_denominator(context: RuleContext, params):
    return [Finding(need.path, 'No reviewed, compatible nonzero denominator covers this request.',
                    dict(kind=need.kind, metric=need.metric,
                         missing=[dict(path=c.path, geo=c.geo, period=c.period, reason=c.reason)
                                  for c in need.missing_cells]))
            for need in context.denominator_needs if not need.compatible or need.missing_cells]


def no_future_values(context: RuleContext, params):
    return [Finding(p.path, 'The output period exceeds the selected source publication horizon.',
                    dict(source_id=p.source_id, period=p.period, last_published=p.last_published))
            for p in context.output_periods if p.last_published is not None and p.period > p.last_published]


def published_endpoints(context: RuleContext, params):
    return [Finding(e.path, 'An input endpoint is unavailable: '+str(e.reason or ('zero base' if e.zero else 'unsupported partial scope')),
                    dict(source_id=e.source_id, geo=e.geo, period=e.period, published=e.published,
                         zero=e.zero, partial=e.partial, reason=e.reason), e.op)
            for e in context.endpoints if not e.published or e.zero or e.partial]


def no_cross_geo_sum(context: RuleContext, params):
    return [Finding(op.path, 'A country sum is not executable; use a published aggregate or rank the members.')
            for op in context.operations if op.op == 'aggregate' and op.fn == 'sum' and op.across == 'geo']


def allowed_operations(context: RuleContext, params):
    findings = [Finding(op.path+'/op', 'Allowed operations: '+', '.join(context.allowed_operations)+'.',
                    dict(allowed=list(context.allowed_operations)))
            for op in context.operations if op.op not in context.allowed_operations
            and not (op.op == 'aggregate' and op.fn == 'sum' and op.across == 'geo')]
    findings.extend(Finding(need.path, 'Normalization arithmetic is unavailable. Allowed operations: '+
                            ', '.join(context.allowed_operations)+'.', dict(allowed=list(context.allowed_operations)))
                    for need in context.denominator_needs if need.compatible)
    return findings


CHECKS = MappingProxyType(dict(
    ids_exist=ids_exist,
    entity_origins=entity_origins,
    no_not_held_collision=no_not_held_collision,
    periods_held=periods_held,
    missing_values=missing_values,
    bounded_size=bounded_size,
    aggregates_apart=aggregates_apart,
    unit_alignment=unit_alignment,
    frequency_alignment=frequency_alignment,
    comparability_alignment=comparability_alignment,
    published_endpoints=published_endpoints,
    no_cross_geo_sum=no_cross_geo_sum,
    allowed_operations=allowed_operations,
    missing_denominator=missing_denominator,
    no_future_values=no_future_values,
))

# Repair names are requests to the compiler. Only the compiler may expose a
# resulting patch after compiling it and checking its data coverage.
REPAIRS = frozenset({
    'choose_catalogue_id', 'cite_or_drop_entity', 'drop_not_held', 'ask_entity',
    'clamp_period', 'common_period', 'drop_missing_geos', 'top_n', 'named_set',
    'move_aggregates_to_reference',
    'show_native_separately', 'annual_binding', 'common_endpoints',
    'use_published_aggregate', 'rank_members', 'allowed_native_output',
    'absolute_values', 'rank_absolute', 'published_series', 'median_across',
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
