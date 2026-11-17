"""Symbolic operands and coverage from a frozen catalogue, without calculations."""
from dataclasses import replace
from decimal import Decimal, InvalidOperation

from railway_engine.catalogue import CatalogueError
from railway_engine.catalogue.service import periods
from railway_engine.calculations.core import _STATUS
from .types import Endpoint, FieldIssue, Operand, Operation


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
                   sem.get('geo_rollup'), definition)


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


def usable_outputs(plan, cat):
    """Each requested output needs a usable value; unrelated native cells do not count.

    This follows availability only. All numerical values still come exclusively
    from the registered executor. A normal partial Ask remains executable.
    """
    native = [{(geo, period): cell(cat, source, geo, period)
               for geo in source['geos'] for period in periods(plan.frequency, plan.period_from, plan.period_to)}
              for source in plan.sources]
    if not native:
        return False
    current, steps = dict(native[0]), []
    for step in plan.steps:
        op = step['op']
        if op == 'append':
            current.update(native[step['source']])
        elif op == 'select_point':
            current = {key: state for key, state in current.items() if key[1] == step['period']}
        elif op in ('change.diff', 'change.pct', 'summary'):
            changed = {}
            for geo in plan.geos:
                left = current.get((geo, step['from']), {})
                right = current.get((geo, step['to']), {})
                usable = left.get('published') and right.get('published') and not left.get('partial') and not right.get('partial')
                if op in ('change.pct', 'summary'): usable = usable and not left.get('zero')
                changed[(geo, step['to'])] = dict(published=bool(usable), partial=False, zero=False)
            current = changed
        elif op == 'rank':
            if any(state['partial'] for state in current.values()): return False
            current = {key: state for key, state in current.items() if state['published']}
        elif op == 'top_n':
            # Ordering does not affect whether at least one published row exists.
            current = dict(list(current.items())[:step['n']])
        steps.append(any(state['published'] for state in current.values()))
    return all(all(any(state['published'] for state in source.values()) for source in native)
               if output['show'] == 'series' else steps[output['step']] for output in plan.outputs)
