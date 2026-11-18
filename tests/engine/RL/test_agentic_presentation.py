from types import SimpleNamespace

import pytest


def test_presentation_uses_compiled_reading_and_durable_actions():
    from railway_engine.runtime.loop.presentation import presentation_parts
    pipeline = SimpleNamespace(understood_as='Understood as: passengers; Hungary and Austria; 2010 to 2015.',
        not_applied=(), corrections=({'text': "Read 'hungurary' as Hungary.", 'undo': {'geos': []}},),
        assumptions=({'code': 'GEO_SET', 'text': 'Use reporting countries.', 'material': True,
                      'alternative': {'geo_set': {'id': 'eu_members'}}},))
    ref = {'ask_id': 'answer', 'version': 1}
    def offer(ident, kind, patch):
        return dict(id=ident, kind=kind, label=ident, patch=patch,
                    action=dict(kind='ask_patch', stored_ask_ref=ref, patch_ref=ident))
    offers = [offer('undo-1', 'undo', {'geos': []}),
              offer('eu-1', 'alternative', {'geo_set': {'id': 'eu_members'}}),
              offer('next', 'suggestion', {'steps': []})]
    parts = presentation_parts(pipeline, ref, offers, focus_claim_ids=['claim-at'])
    assert parts['data-understood'] == dict(stored_ask_ref=ref, text=pipeline.understood_as,
        not_applied=[], focus_claim_ids=['claim-at'])
    assert parts['data-corrections']['items'][0]['undo'] == offers[0]['action']
    assert parts['data-assumptions']['items'][0]['alternatives'][0]['action'] == offers[1]['action']
    assert parts['data-suggestions']['items'][0]['action'] == offers[2]['action']
    assert 'patch' not in parts['data-suggestions']['items'][0]
    assert set(parts['data-suggestions']['items'][0]['action']) == {'kind', 'stored_ask_ref', 'patch_ref'}


def test_missing_durable_correction_is_never_silently_dropped():
    from railway_engine.runtime.loop.presentation import presentation_parts
    pipeline = SimpleNamespace(understood_as='Understood as: Hungary.', not_applied=(),
        corrections=({'text': "Read 'hungurary' as Hungary.", 'undo': {'geos': []}},), assumptions=())
    with pytest.raises(ValueError, match='correction'):
        presentation_parts(pipeline, {'ask_id': 'answer', 'version': 1}, [])
