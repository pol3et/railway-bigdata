"""Regression for live Russian planning: every correction is reversible."""
from railway_engine.ask.compile import compile_ask
from tests.engine.AP.fixtures import ask, snapshot


def test_metric_and_highlight_interpretations_have_real_undo_or_compiled_recovery():
    value = ask(2)
    value['measures'][0]['from'] = {'heard': 'пассажиро-километры'}
    value['highlight'][0]['from'] = {'heard': 'Австрии'}
    value['geo_set']['from'] = {'heard': 'всеми странами'}
    question = 'пассажиро-километры в Австрии в 2025 году по сравнению со всеми странами'
    pipeline = compile_ask(value, snapshot(), question=question)
    corrections = {c['id']: c for c in pipeline.corrections}
    assert corrections['AT']['undo'] == {'highlight': []}
    metric = corrections['rail.passenger_km']
    assert metric['undo'] == {'measures': []}
    assert metric['validation'] == 'needs_question'
    assert len(metric['recovery_options']) >= 2
    assert all(option['pipeline_sha256'] for option in metric['recovery_options'])
