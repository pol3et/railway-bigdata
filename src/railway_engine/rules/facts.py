"""Symbolic operands and coverage from a frozen catalogue, without calculations."""
from dataclasses import replace
from decimal import Decimal, InvalidOperation

from railway_engine.catalogue import CatalogueError
from railway_engine.catalogue.service import periods
from railway_engine.calculations.core import _STATUS
from .types import DenominatorNeed, Endpoint, FieldIssue, MissingCell, Operand, Operation, OutputPeriod


def published_periods(cat, binding, geos, *, include_missing=True):
    """Publisher span, or numeric horizon, at the binding/cohort's frozen cut."""
    series = {s['id'] for s in cat._series(binding)
              if s['dimensions'][binding['dimension_map']['geo']] in geos}
    padding = {c['record_id'] for c in cat.snapshot.get('captures', [])
               if c.get('selector', {}).get('selector_type') == 'csv_cell'
               and c['selector'].get('row_ordinal') == 0}
    held = sorted({o['period_key'] for o in cat.snapshot['observations']
                   if o['series_id'] in series and o.get('record_id') not in padding
                   and (include_missing or o['has_value'])})
    for label in held:
        periods(binding['frequency'], label, label)
    return held


def output_periods(ask, source_id, last_published, resolved_to, *, metadata_horizon=None):
    requested = [('/period/to', resolved_to)]
    requested.extend((f'/steps/{i}/{key}', step[key]) for i, step in enumerate(ask['steps'])
                     for key in ('from', 'to', 'period', 'base_period') if key in step)
    result = []
    for path, label in requested:
        try:
            periods(ask['frequency']['value'], label, label)
        except CatalogueError:
            continue  # P-FREQ-1 owns malformed/mismatched labels.
        # An implicit full history may show publisher-declared gaps. Explicit
        # requested values and calculation endpoints retain the numeric horizon.
        horizon = (metadata_horizon if path == '/period/to' and ask['period'].get('anchor')
                   else last_published)
        result.append(OutputPeriod(path, source_id, label, horizon))
    return tuple(result)


def denominator_needs(ask, sources, cat, declarations):
    normalization = ask.get('normalization')
    if normalization is None:
        return ()
    denominator = normalization['denominator']
    metric_key = denominator['metric'] if denominator else None
    metric = cat.metrics.get(metric_key)
    compatible, gaps = False, []
    for kind, binding_id in declarations:
        if kind != normalization['kind'] or metric is None:
            continue
        try:
            binding = cat._binding(binding_id)
        except CatalogueError:
            continue
        if binding['metric_id'] != metric['id'] or binding['frequency'] != ask['frequency']['value']:
            continue
        missing = []
        for source in sources:
            for geo in source['geos']:
                for period in periods(source['frequency'], source['period_from'], source['period_to']):
                    state = cell(cat, {'binding_id': binding_id}, geo, period)
                    if not state['published'] or state['zero'] or state['partial']:
                        missing.append(MissingCell('/normalization/denominator', geo, period,
                                                   state['reason'] or ('zero denominator' if state['zero'] else 'partial denominator')))
        if sources and not missing:
            compatible = True
            gaps = []
            break
        gaps.extend(missing)
    return (DenominatorNeed('/normalization', normalization['kind'], metric_key, compatible, tuple(gaps)),)


def frequency_issues(ask):
    frequency = ask['frequency']['value']
    issues = []
    fields = [('/period/'+key, ask['period'][key]) for key in ('from', 'to') if ask['period'].get(key)]
    fields += [(f'/steps/{i}/{key}', step[key]) for i, step in enumerate(ask['steps'])
               for key in ('from', 'to', 'period', 'base_period') if key in step]
    for path, label in fields:
        try:
            periods(frequency, label, label)
        except CatalogueError:
            issues.append(FieldIssue(path, 'Period label does not match the requested frequency.'))
    return tuple(issues)


def cell(cat, source, geo, period):
    binding = cat._binding(source['binding_id'])
    series = [s for s in cat._series(binding) if s['dimensions'][binding['dimension_map']['geo']] == geo]
    observation = cat.observations.get((series[0]['id'], period)) if len(series) == 1 else None
    value, published = None, False
    if observation and observation.get('has_value') and observation.get('value_num') is not None:
        try:
            value = Decimal(str(observation['value_num']))
            published = value.is_finite() and observation.get('value_status') in _STATUS
        except InvalidOperation:
            pass
    partial = bool(observation and 'partial' in observation.get('cell_flags', []))
    return dict(published=published, zero=bool(published and value == 0), partial=partial,
                reason=(observation or {}).get('missing_reason') or (None if published else 'not_observed'))


def operand(cat, source):
    sem = cat.semantics[cat._binding(source['binding_id'])['semantics_id']]
    definition = tuple(tuple(sem[key]) if key == 'additive_axes' and isinstance(sem.get(key), list)
                       else sem.get(key) for key in ('measure_kind', 'time_rollup', 'geo_rollup', 'additive_axes'))
    return Operand('/sources/'+source['id'], source['id'], source['metric_version_id'],
                   source['publisher_id'], source['comparability_class'], source['frequency'],
                   sem.get('unit_code'), sem.get('unit_dimension'), sem.get('scale_to_base'),
                   sem.get('geo_rollup'), definition, source['binding_id'], source['metric_id'],
                   cat._binding(source['binding_id'])['dataset_id'])


def operation_facts(ask, sources, cat):
    """Follow transformed units while preserving the originating definition identity."""
    native = tuple(operand(cat, s) for s in sources)
    current = native[:1]
    operations, endpoints = [], []
    selected_period, changed = None, False
    for i, step in enumerate(ask['steps']):
        op, path = step['op'], f'/steps/{i}'
        if op == 'append' and step['source'] < len(native):
            current += (native[step['source']],)
        operations.append(Operation(path, op, current, step.get('fn'), step.get('across')))
        keys = ('base_period',) if op == 'rescale.index_base' else ('from', 'to') if op in ('change.pct', 'change.diff', 'summary') else ()
        for item in current:
            source = next(s for s in sources if s['id'] == item.source_id)
            for geo in source['geos']:
                if op == 'rank' and selected_period is not None and not changed:
                    state = cell(cat, source, geo, selected_period)
                    if state['partial']:
                        endpoints.append(Endpoint(path, op, item.source_id, geo, selected_period,
                                                  True, False, True, 'unsupported partial scope'))
                # Index consumes the entire series; a partial group without a
                # membership proof is unsupported by the numerical executor.
                partial_scope = op == 'rescale.index_base' and any(
                    cell(cat, source, geo, p)['partial'] for p in periods(source['frequency'], source['period_from'], source['period_to']))
                for key in keys:
                    state = cell(cat, source, geo, step[key])
                    state['zero'] &= key == 'base_period' or (key == 'from' and op in ('change.pct', 'summary'))
                    state['partial'] |= partial_scope
                    endpoints.append(Endpoint(path+'/'+key, op, item.source_id, geo, step[key], **state))
        if op == 'rescale.index_base':
            current = tuple(replace(o, unit_code='index', unit_dimension='dimensionless', scale_to_base='1') for o in current)
        elif op == 'change.pct':
            current = tuple(replace(o, unit_code='percent', unit_dimension='dimensionless', scale_to_base='0.01') for o in current)
        if op == 'select_point': selected_period = step['period']
        if op in ('change.pct', 'change.diff', 'summary'): changed = True
    return tuple(operations), tuple(endpoints)


def output_coverage(plan, cat):
    """Count displayed analytic cells symbolically, including dependent gaps.

    Context columns retained by the executor are not extra output measures.
    No number or ranking is calculated here. Numerical work remains exclusively
    in the executor; every requested output must have at least one usable cell.
    """
    from railway_engine.calculations.arithmetic import OPERATIONS
    if (any(step['op'] in OPERATIONS or step.get('input') for step in plan.steps)
            or any(m.get('scope') for m in plan.ask['measures'])
            or any(output.get('source') is not None for output in plan.outputs)):
        from railway_engine.ask.arithmetic import output_coverage as arithmetic_coverage
        return arithmetic_coverage(plan,cat)
    native = [{(geo, period): cell(cat, source, geo, period)
               for geo in source['geos'] for period in periods(plan.frequency, plan.period_from, plan.period_to)}
              for source in plan.sources]
    if not native:
        return dict(usable=False, output_cells=0, usable_output_cells=0, missing=[])
    current, steps, summary = dict(native[0]), [], None
    for step in plan.steps:
        op = step['op']
        if op == 'append':
            current.update(native[step['source']])
        elif op == 'select_point':
            current = {key: state for key, state in current.items() if key[1] == step['period']}
        elif op in ('change.diff', 'change.pct', 'summary'):
            changed, percentages = {}, {}
            for geo in plan.geos:
                left = current.get((geo, step['from']), {})
                right = current.get((geo, step['to']), {})
                usable = left.get('published') and right.get('published') and not left.get('partial') and not right.get('partial')
                percentage_usable = usable and not left.get('zero')
                if op == 'change.pct': usable = percentage_usable
                changed[(geo, step['to'])] = dict(published=bool(usable), partial=False, zero=False,
                                                 reason=None if usable else 'unavailable endpoint or zero base')
                percentages[(geo, step['to'])] = dict(published=bool(percentage_usable), partial=False, zero=False,
                                                     reason=None if percentage_usable else 'unavailable endpoint or zero base')
            current = changed
            summary = percentages if op == 'summary' else None
        elif op == 'rescale.index_base':
            indexed = {}
            for key, state in current.items():
                base = current.get((key[0], step['base_period']), {})
                usable = state['published'] and base.get('published') and not base.get('zero') and not base.get('partial')
                indexed[key] = state | dict(published=bool(usable), reason=None if usable else 'unavailable index base or input')
            current = indexed
        elif op == 'rank':
            if any(state['partial'] for state in current.values()):
                return dict(usable=False, output_cells=0, usable_output_cells=0, missing=[])
            # Ranking retains missing inputs as visible, unranked rows.
        elif op == 'top_n':
            # top_n alone excludes missing rows. Ordering does not affect
            # analytic cell counts or whether a published row exists.
            current = dict([(key, state) for key, state in current.items()
                            if state['published']][:step['n']])
        steps.append((dict(current), dict(summary) if summary is not None else None))
    count, observed, valid, missing = 0, 0, True, []
    for i, output in enumerate(plan.outputs):
        groups = native if output['show'] == 'series' else [g for g in steps[output['step']] if g is not None]
        for group in groups:
            usable = sum(bool(s['published']) for s in group.values())
            count += len(group)
            observed += usable
            valid &= usable > 0
            missing.extend(dict(path=f'/outputs/{i}', geo=geo, period=period,
                                reason=state.get('reason') or 'unavailable input')
                           for (geo, period), state in group.items() if not state['published'])
    # Reference lines are separately displayed outputs, never rank operands.
    for source in plan.sources:
        for geo in plan.reference_geos:
            group = [(p, cell(cat, source, geo, p))
                     for p in periods(plan.frequency, plan.period_from, plan.period_to)]
            usable = sum(bool(state['published']) for _, state in group)
            count += len(group)
            observed += usable
            valid &= usable > 0
            missing.extend(dict(path='/references/'+source['id'], geo=geo, period=period,
                                reason=state['reason'] or 'unavailable reference')
                           for period, state in group if not state['published'])
    return dict(usable=valid, output_cells=count, usable_output_cells=observed, missing=missing)


def usable_outputs(plan, cat):
    return output_coverage(plan, cat)['usable']
