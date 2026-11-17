"""Project a compiled reading onto durable chip actions; no model prose."""
from copy import deepcopy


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
