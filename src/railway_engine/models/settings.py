"""Public profiles and opt-in, non-evaluating hosted credential loading."""
from dataclasses import dataclass, field
import json
import os
from datetime import UTC, datetime
from pathlib import Path


class ModelUnavailable(RuntimeError):
    """Explicit refusal; caller can wait or offer a new task on fallback."""


class RateBasisNotConfigured(ModelUnavailable):
    """The selected profile has no owner-reviewed public pricing basis."""
    code = 'RATE_BASIS_NOT_CONFIGURED'

    def __init__(self, profile):
        self.profile = profile
        super().__init__(f'{profile} rate basis not configured')


@dataclass
class Settings:
    data: dict

    @property
    def version(self):
        return self.data['version']

    def role(self, label):
        label = self.data['aliases'].get(label, label)
        if label not in self.data['roles']:
            raise ValueError(f'Unknown or deferred model role: {label}')
        return self.data['roles'][label].copy()


def load_settings(path=None):
    path = Path(path) if path else Path(__file__).resolve().parents[3] / 'config/roles.yaml'
    # JSON is deliberately used as the portable YAML subset; no extra YAML dependency.
    return Settings(json.loads(path.read_text()))


@dataclass
class Profile:
    name: str
    provider: str
    model_id: str
    family: str | None
    capabilities: dict = field(default_factory=dict)
    adapter: str = 'chat'
    revision: str | None = None
    capability_record_sha: str | None = None
    base_url: str | None = None
    api_key: str | None = field(default=None, repr=False)
    reasoning_effort: str | None = None

    allow_http: bool = False
    server_revision: str | None = None
    template_revision: str | None = None
    role_setting_version: str | None = None
    prompt_manifest_sha256: str | None = None
    configured_limits: dict = field(default_factory=dict)

    def __post_init__(self):
        if self.reasoning_effort not in (None,'low','medium','high'):
            raise ModelUnavailable('Invalid reasoning effort; expected low, medium or high')

    def check(self, role, images=None, evaluated_family=None):
        if self.name not in ('course', 'hosted'):
            raise ModelUnavailable('Profile disabled')
        if role == 'analyst' and not all(self.capabilities.get(k) is True
                for k in ('tool_calling','named_tool_choice')):
            raise ModelUnavailable('Analyst requires verified tool qualification')
        if images and self.capabilities.get('image_input') is not True:
            raise ModelUnavailable('Profile image input is unverified')
        own_family = (self.family or '').strip().casefold()
        other_family = (evaluated_family or '').strip().casefold()
        if role in ('label.prelabel','judge') and (
                not own_family or not other_family or own_family == other_family):
            raise ModelUnavailable('Independent, known model family required')


def load_hosted_environment(environ=None):
    """Compatibility entry point; parsing is shared with course composition."""
    from .composition import load_profile_environment
    return load_profile_environment('hosted', environ)


def profile_from_environment(name, *, settings=None, record=None, environ=None):
    """Legacy unqualified construction; records always use the live resolver."""
    if record is not None:
        from .composition import resolve_profile
        return resolve_profile(environ, profile_name=name, record=record)
    env=load_hosted_environment(environ) if name=='hosted' else dict(os.environ if environ is None else environ)
    config=(settings or load_settings()).data['profiles'][name]
    record=record or {}
    return Profile(name,record.get('provider','openai' if name=='hosted' else 'course'),
        env.get(config['model_env'],''),record.get('family'),capabilities=dict(record.get('outcomes',{})),
        adapter=config['adapter'],revision=record.get('model_revision'),base_url=env.get(config['base_url_env']),
        api_key=env.get(config['api_key_env']),reasoning_effort=env.get(config.get('reasoning_effort_env','')) or None)


def budget_limits_from_environment(environ=None):
    env=os.environ if environ is None else environ
    # The deployed admission function's 500,000 micro-dollar ceiling remains a
    # stricter bound than the live attempt's $1 maximum. Never alter old DDL.
    try:
        cap=int(env.get('RAIL_MODEL_SCOPE_CAP_MICRO_USD','500000'))
        if not 1<=cap<=500000:
            raise ValueError()
    except (ValueError,TypeError):
        raise ModelUnavailable('Invalid model scope cap') from None
    scope=env.get('RAIL_MODEL_BUDGET_SCOPE','b-xchain')
    try:
        run_cap=int(env.get('RAIL_MODEL_RUN_CAP_MICRO_USD',min(cap,100000 if scope in ('b-xchain-live','b-xweb-live') else 20000)))
        if not scope or not 1<=run_cap<=cap: raise ValueError()
    except (ValueError,TypeError):
        raise ModelUnavailable('Invalid model run cap or scope') from None
    return dict(budget_scope=scope,scope_cap_micro_usd=cap,run_cap_micro_usd=run_cap)


def rate_card_path(profile_name, environ=None):
    """Route public defaults; an explicit override is validated by the consumer."""
    env=os.environ if environ is None else environ
    if profile_name not in ('hosted','course'):
        raise ModelUnavailable('No rate card for selected profile')
    if env.get('RAIL_MODEL_RATE_CARD'):
        return Path(env['RAIL_MODEL_RATE_CARD']).expanduser()
    manifest=Path(__file__).resolve().parents[3]/'config/models/rates.json'
    try:
        data=json.loads(manifest.read_text())
        if data['schema_version']!=1: raise ValueError()
        card=data['profiles'][profile_name]['rate_card']
        if card is None: raise RateBasisNotConfigured(profile_name)
        if not isinstance(card,str) or not card: raise ValueError()
        path=manifest.parent/card
        if not path.resolve().is_relative_to(manifest.parent.resolve()): raise ValueError()
        return path
    except (OSError,KeyError,TypeError,ValueError):
        raise ModelUnavailable('Invalid public model rate manifest') from None


def rate_card_from_config(path=None, *, profile=None):
    path=Path(path) if path else rate_card_path(profile.name if profile else 'hosted',{})
    try:
        rate=json.loads(path.read_text())
        rate.pop('verified_on')
        fields=('input_micro_usd_per_million','cached_micro_usd_per_million',
                'cache_write_micro_usd_per_million','output_micro_usd_per_million')
        if any(type(rate.get(k)) is not int or rate[k]<0 for k in fields): raise ValueError()
        if not rate.get('version') or not rate.get('source_note'): raise ValueError()
        # A reviewed free course basis follows the owner-configured model identity.
        # Paid cards and hosted cards always require an exact model match.
        if rate.get('model_id') == '*':
            if ((profile and profile.name != 'course') or rate.get('provider_profile') != 'course'
                    or not all(rate[k] == 0 for k in fields)):
                raise ValueError()
            if profile: rate['model_id'] = profile.model_id
        if profile and (rate.get('provider_profile')!=profile.name or rate.get('model_id')!=profile.model_id): raise ValueError()
        if rate.get('provider_profile')=='course' and all(rate[k]==0 for k in fields):
            if not isinstance(rate.get('no_charge_basis'),str) or not rate['no_charge_basis'].strip(): raise ValueError()
            rate['source_note'] += '; no-charge basis: '+rate['no_charge_basis']
        rate.pop('no_charge_basis',None)
        rate['valid_from']=datetime.now(UTC).isoformat()
        allowed={'provider_profile','model_id','version','source_note','valid_from',*fields}
        if set(rate)!=allowed: raise ValueError()
        return rate
    except (OSError,KeyError,TypeError,ValueError):
        raise ModelUnavailable('No matching reviewed model rate card') from None


def select_profile(role, settings, profiles, *, health=None, evaluated_family=None, images=None):
    """Host calls only at task start; the returned profile is pinned for that task."""
    setting = settings.role(role)
    indexed = {profile.name:profile for profile in profiles}
    for position,name in enumerate(setting['profile_order']):
        profile = indexed.get(name)
        if not profile or (name == 'hosted' and not setting['hosted_allowed']):
            continue
        if health and name in health and not health[name].available():
            continue
        try:
            profile.check(setting['label'],images,evaluated_family)
        except ModelUnavailable:
            continue
        return {'profile':profile,'fallback':position>0,
                'announcement':'answered by the fallback model' if position>0 else None}
    raise ModelUnavailable('No eligible profile for role')
