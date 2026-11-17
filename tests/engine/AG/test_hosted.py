"""Evaluation settings stay isolated; hosted entry always requires opt-in."""
import pytest
from railway_engine.evaluation.agentic.hosted import evaluation_settings,budget_limits
from railway_engine.models.settings import load_settings


def test_evaluation_roles_are_isolated():
    original=load_settings();configured=evaluation_settings(original)
    assert configured.role('eval.case')['concurrency']==4
    assert configured.role('eval.case')['calls_per_day']==4000
    assert original.role('eval.case')['concurrency']==1
    assert configured.role('analyst')==original.role('analyst')
    assert evaluation_settings(configured).version==configured.version


def test_hosted_is_opt_in_before_any_database_or_provider_call(tmp_path):
    from railway_engine.evaluation.agentic.cli import main
    with pytest.raises(SystemExit) as exc:
        main(['run','--arm','hosted','--output',str(tmp_path/'report')])
    assert exc.value.code==2
    assert list(tmp_path.iterdir())==[]


def test_caps_are_per_campaign_and_never_enlarge_lower_admission_limits():
    assert budget_limits('full','campaign')['scope_cap_micro_usd']==1000000
    assert budget_limits('pr','campaign')['scope_cap_micro_usd']==100000
    assert budget_limits('full','campaign',{'scope_cap_micro_usd':7,'run_cap_micro_usd':3})==dict(
        budget_scope='campaign',scope_cap_micro_usd=7,run_cap_micro_usd=3)
    with pytest.raises(ValueError):budget_limits('other','campaign')
