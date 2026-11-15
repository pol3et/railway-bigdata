import importlib.util
import json
from pathlib import Path

import pytest

spec=importlib.util.spec_from_file_location('live_smoke',Path(__file__).with_name('smoke.py'))
smoke=importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


def test_development_defaults_preserve_explicit_values():
    assert hasattr(smoke,'live_environment'), 'Live configuration missing'
    env=smoke.live_environment({'RAIL_HOSTED_ENV_FILE':'/dummy/not-read'})
    assert env['RAIL_HOSTED_MODEL']=='gpt-6-luna' and env['RAIL_HOSTED_REASONING_EFFORT']=='medium'
    assert env['RAIL_HOSTED_BASE_URL']=='https://api.openai.com/v1'
    assert env['RAIL_HOSTED_ENV_FILE']=='/dummy/not-read' and 'RAIL_HOSTED_API_KEY' not in env
    assert smoke.live_environment({'RAIL_HOSTED_REASONING_EFFORT':'low'})['RAIL_HOSTED_REASONING_EFFORT']=='low'


def test_budget_counts_prior_runs_and_keeps_unresolved_reservations(tmp_path):
    assert hasattr(smoke,'remaining_cap'), 'Attempt-wide budget journal missing'
    assert smoke.remaining_cap(tmp_path)==500000  # Existing SQL's stricter admission ceiling.
    (tmp_path/'live-budget-one.json').write_text(json.dumps({'charged_micro_usd':600000}))
    assert smoke.remaining_cap(tmp_path)==400000
    (tmp_path/'live-budget-unresolved.json').write_text(json.dumps({'charged_micro_usd':400000,'unresolved':True}))
    with pytest.raises(RuntimeError,match='budget'):
        smoke.remaining_cap(tmp_path)


def test_luna_rate_card_is_explicit_and_sourced():
    rate=json.loads((Path(__file__).resolve().parents[3]/'config/models/gpt-6-luna.rate.json').read_text())
    assert rate['model_id']=='gpt-6-luna' and rate['provider_profile']=='hosted'
    assert [rate[k] for k in ('input_micro_usd_per_million','cached_micro_usd_per_million','output_micro_usd_per_million')]==[100000,10000,500000]
    assert 'https://developers.openai.com/api/docs/pricing' in rate['source_note'] and '2026-11-16' in rate['source_note']


def test_budget_snapshot_serializes_postgres_decimal_sums():
    from decimal import Decimal
    from tests.engine.RL import docker_case
    assert hasattr(docker_case,'budget_record'), 'Budget serialization missing'
    record=docker_case.budget_record([{'charged_micro_usd':Decimal(24),'usage_known':True}])
    assert json.loads(json.dumps(record))['charged_micro_usd']==24


def test_budget_journal_accepts_previous_decimal_string(tmp_path):
    (tmp_path/'live-budget-previous.json').write_text('{"charged_micro_usd":"95"}')
    assert smoke.remaining_cap(tmp_path)==500000
