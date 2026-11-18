"""Compile durable navigation choices before exposing any action to a client."""
from copy import deepcopy
from uuid import uuid4

from railway_engine.ask.compile import CompileError, apply_patch


def proof(patch, pipeline):
    observed = pipeline.coverage['observed']
    if observed < 1:
        raise CompileError('NO_EVIDENCE')
    return dict(patch=deepcopy(patch), pipeline_sha256=pipeline.sha256,
                snapshot_sha256=pipeline.snapshot_sha256, observed_cells=observed)


def offer(kind, label, patch, proofs, *, validation='compiled', **metadata):
    ident = str(uuid4())
    return dict(id=ident, kind=kind, label=label[:200], patch=deepcopy(patch),
        stored=dict(patch_id=ident, kind=kind, label=label[:200], patch_format='ask-field-merge/1',
                    patch=deepcopy(patch), validation=validation, proof=proofs), **metadata)


def confirmation(pipeline, item):
    """A same-scope confirmation is labeled as such, never a fictitious scope.

    Some compiler disclosures have no alternative in held data. The action
    retains the exact accepted field and is freshly checked like every offer.
    """
    code = item['code']
    if code == 'FREQUENCY_ANNUAL':
        return 'Keep annual frequency', {'frequency': deepcopy(pipeline.ask['frequency'])}
    if code.startswith('PERIOD_'):
        return 'Keep this period', {'period': deepcopy(pipeline.ask['period'])}
    if code.startswith('GEO_SET'):
        return 'Keep this country set', {'geo_set': deepcopy(pipeline.ask['geo_set'])}
    if code == 'PUBLISHED_AGGREGATE':
        return 'Keep the published aggregate', {'geos': deepcopy(pipeline.ask['geos'])}
    return 'Keep this reading', {'outputs': deepcopy(pipeline.ask['outputs'])}


def suggestions(pipeline):
    ask = pipeline.ask
    if ask['outputs'] != [{'show': 'series'}]:
        yield 'Show the native series', {'outputs': [{'show': 'series'}]}
    steps = deepcopy(ask['steps'])
    if not steps:
        steps = [dict(op='select_point', period=pipeline.period_to)]
    if steps[-1]['op'] in ('select_point', 'change.pct', 'change.diff'):
        steps.append(dict(op='rank', order='desc'))
        yield 'Rank the countries', dict(steps=steps, outputs=[dict(show='step', step=len(steps)-1)])
    elif steps[-1]['op'] == 'rank':
        steps.append(dict(op='top_n', n=5))
        yield 'Show the top five', dict(steps=steps, outputs=[dict(show='step', step=len(steps)-1)])


async def build_offers(pipeline, compile_value):
    """compile_value receives a complete Ask under the original trusted context."""
    offers = []
    async def checked(patch):
        frozen = await compile_value(apply_patch(pipeline.ask, patch))
        return proof(patch, frozen.pipeline)

    for index, correction in enumerate(pipeline.corrections):
        patch = correction['undo']
        if patch is None:
            raise CompileError('UNDO_UNAVAILABLE')
        validation = correction.get('validation', 'compiled')
        if validation == 'needs_question':
            proofs = []
            for recovery in correction['recovery_options'][:4]:
                try:
                    proofs.append(await checked(recovery['patch']))
                except CompileError:
                    continue
            if len(proofs) < 2:
                raise CompileError('UNDO_RECOVERY_UNAVAILABLE')
        else:
            proofs = [await checked(patch)]
        offers.append(offer('undo', 'Undo: '+correction['text'], patch, proofs,
                            validation=validation, correction_index=index))
    for index, assumption in enumerate(pipeline.assumptions):
        patch = assumption.get('alternative')
        label = 'Use the checked alternative'
        if patch is None:
            label, patch = confirmation(pipeline, assumption)
        offers.append(offer('alternative', label, patch, [await checked(patch)], assumption_index=index))
    for label, patch in suggestions(pipeline):
        try:
            checked_proof = await checked(patch)
        except CompileError:
            continue
        if any(o['patch'] == patch for o in offers):
            continue
        offers.append(offer('suggestion', label, patch, [checked_proof]))
        if sum(o['kind'] == 'suggestion' for o in offers) == 3:
            break
    return offers


def attach_actions(offers, stored_ref):
    return [deepcopy(o) | {'action': dict(kind='ask_patch', stored_ask_ref=deepcopy(stored_ref),
                                        patch_ref=o['stored']['patch_id'])} for o in offers]
