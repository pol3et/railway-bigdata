"""Frozen replay selection and admission accounting for model comparisons."""
from pathlib import Path
import json
import sys

sys.path.insert(0, str(Path(__file__).parent))
from model_replay import replay_set, exposure, eligible


def test_replay_keeps_all_declared_failures_and_complete_prefixes():
    questions = json.loads(Path(__file__).with_name('questions.json').read_text())
    replay = replay_set(questions)
    assert [c['id'] for c in replay['J3']] == ['gap-2', 'gap-4', 'gap-5', 'gap-10']
    assert len(replay['J2']) == 6
    assert len({c['kind'] for c in replay['J2']}) == 6
    assert len(replay['J6']) == 8
    assert len(replay['J4']) == 9  # Original seed and eight language edits.
    assert [len(c['turns']) for c in replay['J7']] == [20, 20]
    assert [c['id'] for c in replay['J7']] == ['long-CZ', 'long-DE']
    assert replay['J4'] == questions['chart_actions'][:9]


def test_exposure_counts_only_model_experiment_and_unknown_reservations():
    calls = [dict(budget_scope='defense-v-verify-r1', cost_micro_usd=360330, reserved_micro_usd=14535),
             dict(budget_scope='defense-model-luna-low', cost_micro_usd=10, reserved_micro_usd=-2),
             dict(budget_scope='defense-model-luna-high', cost_micro_usd=0, reserved_micro_usd=200)]
    assert exposure(calls) == 210
    assert exposure(calls, 'defense-model-luna-high') == 200


def test_recommendation_requires_every_threshold_and_complete_replay():
    result = dict(complete=True, median_s=25, rates=dict(J2=1, J3=1, J6=.75, J7=.8))
    assert eligible(result)
    for key in result['rates']:
        assert not eligible(dict(result, rates={**result['rates'], key: 0}))
    assert not eligible(dict(result, complete=False))
    assert not eligible(dict(result, median_s=25.01))


def test_terra_card_matches_published_standard_short_prices():
    from railway_engine.models.settings import Profile, rate_card_from_config
    path = Path(__file__).resolve().parents[3] / 'config/models/gpt-6.1-terra.rate.json'
    card = rate_card_from_config(path, profile=Profile('hosted', 'openai', 'gpt-6.1-terra', None))
    assert card['input_micro_usd_per_million'] == 1000000
    assert card['cached_micro_usd_per_million'] == 50000
    assert card['cache_write_micro_usd_per_million'] == 1250000
    assert card['output_micro_usd_per_million'] == 5000000
