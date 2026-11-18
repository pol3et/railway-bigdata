"""Host presentation policy, content-pinned with the statistics skill."""
import json
from copy import deepcopy
from decimal import Decimal
from pathlib import Path


def answer_policy():
    return json.loads((Path(__file__).resolve().parents[3] /
        'config/skills/statistics/answer-policy.json').read_text())


def reading_context(ask, sources, cat):
    policy = answer_policy()['context']
    notes = []
    for measure, source in zip(ask['measures'], sources):
        metric = cat.metrics[source['metric_id']]
        binding = cat._binding(source['binding_id'])
        if len(sources)>1 and metric.get('definition'):
            notes.append(policy['metric_definition'].format(label=metric['label'],definition=metric['definition']))
        definition = ' '.join(v for v in (binding.get('population_note'),binding.get('definition_note')) if v)
        if definition:
            notes.append(policy['binding_definition'].format(label=metric['label'],definition=definition))
        scope = measure.get('scope') or ask
        if scope['period'].get('anchor')=='latest':
            notes.append(policy['latest'].format(period=source['period_to'],
                frequency='annual' if source['frequency']=='A' else 'quarterly'))
    return list(dict.fromkeys(notes))


def filter_context(step, shape, cat):
    from railway_engine.contracts.display_labels import UNIT_LABELS
    policy = answer_policy()
    unit = shape.semantics['unit_code']
    label = cat.metrics.get(shape.metric_id, {}).get('label', 'Calculated value')
    return policy['context']['filter'].format(metric=label,
        comparison=policy['comparisons'][step['cmp']],
        value=', '.join(format(Decimal(v), ',f') for v in step['values']), unit=UNIT_LABELS.get(unit,unit))


def alternative_context(catalogue):
    """Only accepted catalogue identities authorize an explicit alternative."""
    # planning_context already freezes and validates this metadata. Values and
    # coverage remain behind preview_statistics; no numeric snapshot is needed.
    return list(dict.fromkeys([*(m['metric_key'] for m in catalogue.catalogue.get('metrics', []) if m.get('status')=='accepted'),
        *(b['publisher_id'] for b in catalogue.catalogue.get('bindings', []) if b.get('status')=='accepted'),
        *(g['code'] for g in catalogue.lookup_data.get('geographies', {}).get('geographies', []))]))


def alternative_defaults(ask, *, explicit=False):
    """Canonical witnesses for explicit alternatives, using only typed values.

    A model's prose default is not provenance. For a supported typed default
    the host can name its own policy. Explicit choices may use catalogue-proved
    identity origins; IDs never change and submitted plans never use this path.
    """
    value = deepcopy(ask)
    if explicit:
        # This is only an offered, cell-checked choice, never a submitted Ask.
        # IDs remain unchanged and still pass catalogue/compiler checks; a
        # model-invented origin label is replaced with the host's actual proof.
        origin = {'context':'catalogue.explicit_alternative'}
        for field in ('measures', 'geos', 'highlight', 'references'):
            for entity in value.get(field, []):
                entity['from'] = deepcopy(origin)
        if value.get('publisher'):
            value['publisher']['from'] = deepcopy(origin)
    for scope in [value, *(m['scope'] for m in value.get('measures', []) if m.get('scope'))]:
        for field, ident in [('frequency', scope.get('frequency', {}).get('value')),
                             ('period', scope.get('period', {}).get('anchor'))]:
            if explicit and field == 'frequency' and ident == 'A':
                scope[field]['origin'] = {'default':'frequency.annual'}
            if 'default' not in scope.get(field, {}).get('origin', {}):
                continue
            if field=='frequency' and ident=='A':
                scope[field]['origin']={'default':'frequency.annual'}
            elif field=='period' and ident in ('latest','full_range'):
                scope[field]['origin']={'default':'period.'+ident}
    for measure in value.get('measures', []):
        scope = measure.get('scope')
        if scope and all(scope[field]==value[field] for field in ('frequency','period')):
            measure.pop('scope')  # Identical inherited scope; retain one default witness.
    return value
