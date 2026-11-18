"""Project a compiled reading onto durable chip actions; no model prose."""
from copy import deepcopy
from .statistics_subject import subject


def cell_claim_template(result, row, field, ref='v1'):
    """One checked persisted cell per claim, compatible with value segments."""
    labels = {'value': '', 'rank': 'rank of ', 'difference': 'change in ',
              'percent_change': 'percentage change in ', 'indexed': 'index of '}
    try:
        column = next((c for c in result['columns'] if c['name'] == field), None)
        cell = row['cells'].get(field)
        if (field not in labels or column is None or column['data_type'] != 'decimal'
                or cell is None or cell['value'] is None or not row['evidence_ids']
                or row['values'].get(field) != cell['value'] or 'partial' in cell['cell_flags']):
            raise ValueError('A claim needs a checked, nonempty numeric cell.')
        note = {'observed': '', 'provisional': ' Publisher status: provisional.',
                'estimated_publisher': ' Publisher status: estimated by publisher.'}.get(cell['value_status'])
        if note is None:
            raise ValueError('Unknown publisher status cannot support a numeric claim.')
        if 'break' in cell['cell_flags']:
            note += ' Publisher marks a break in series.'
        label = labels[field] + result['render_tables']['label']
        unit = '' if field == 'rank' else ' ' + column['unit_code']
        caveats = result['render_tables']['source_metadata'].get('caveats', [])
        period = row['values'].get('extreme_periods') or row['values']['period']
        return f"{subject(result, row)}: {label} in {period} was {{{ref}}}{unit}." + note + (' ' + ' '.join(caveats) if caveats else '')
    except (KeyError, TypeError):
        raise ValueError('The persisted numeric claim metadata is incomplete.') from None


def option(offer):
    return dict(id=offer['id'], label=offer['label'], consequence=offer.get('consequence', ''),
                action=deepcopy(offer['action']))


def presentation_parts(pipeline, stored_ref, offers, *, focus_claim_ids=()):
    def matching(kind, patch):
        return [o for o in offers if o['kind'] == kind and o['patch'] == patch]

    corrections = []
    for index, item in enumerate(pipeline.corrections):
        matches = matching('undo', item.get('undo'))
        if not matches:
            raise ValueError('A correction needs a durable undo action.')
        corrections.append(dict(id=f'correction-{index}', text=item['text'], undo=deepcopy(matches[0]['action'])))
    assumptions = []
    for index, item in enumerate(pipeline.assumptions):
        matches = [o for o in offers if o['kind'] == 'alternative' and o.get('assumption_index') == index]
        if not matches:
            matches = matching('alternative', item.get('alternative'))
        if not matches:
            raise ValueError('An assumption needs a durable alternative.')
        assumptions.append(dict(id=f'assumption-{index}', text=item['text'], material=item['material'],
                                alternatives=[option(o) for o in matches[:4]]))
    return {
        'data-understood': dict(stored_ask_ref=deepcopy(stored_ref), text=pipeline.understood_as,
            not_applied=deepcopy(list(pipeline.not_applied)), focus_claim_ids=list(focus_claim_ids)),
        'data-corrections': dict(items=corrections),
        'data-assumptions': dict(items=assumptions),
        'data-suggestions': dict(kind='ask_patch', items=[option(o) for o in offers if o['kind'] == 'suggestion'][:3]),
    }
