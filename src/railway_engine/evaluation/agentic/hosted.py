"""Host-only evaluation policy. Both transports use the ordinary runtime."""
from copy import deepcopy
import json
from railway_engine.models.settings import Settings
from .bank import ROOT


def config():
    return json.loads((ROOT/'config/eval/hosted.json').read_text())


def budget_limits(subset, campaign, existing=None):
    limits=config();existing=existing or {}
    if subset not in ('pr','full') or not campaign:raise ValueError('evaluation subset and campaign required')
    cap=min(limits['caps_micro_usd'][subset],limits['overall_cap_micro_usd'],5000000)
    return dict(budget_scope=campaign,
        run_cap_micro_usd=min(existing.get('run_cap_micro_usd',cap),cap),
        scope_cap_micro_usd=min(existing.get('scope_cap_micro_usd',cap),cap))


def evaluation_settings(original, *, subset='pr'):
    data=deepcopy(original.data);limits=config()
    role=data['roles']['eval.case']
    role.update(calls_per_day=limits['calls_per_day'],concurrency=limits['concurrency'],
        max_output_tokens=limits['max_output_tokens'],cap_micro_usd=min(
            role['cap_micro_usd'] if role['cap_micro_usd'] is not None else 5000000,
            limits['caps_micro_usd'][subset]))
    if not data['version'].endswith('.agentic-eval-2'):data['version']+='.agentic-eval-2'
    return Settings(data)


def model_options(*, subset, campaign, qualification, existing=None):
    from railway_engine.models.settings import load_settings
    from railway_engine.runtime.loop.ports import ModelOptions
    return ModelOptions(profile_name='hosted',qualification_path=qualification,
        budget_limits=budget_limits(subset,campaign,existing),request_namespace=campaign,
        evaluation_settings=evaluation_settings(load_settings(),subset=subset),
        role_override='eval.case',priority_override='batch')
