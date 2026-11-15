"""Public profiles and opt-in, non-evaluating hosted credential loading."""
from dataclasses import dataclass, field
import json
import os
from datetime import UTC, datetime
from pathlib import Path


class ModelUnavailable(RuntimeError):
    """Explicit refusal; caller can wait or offer a new task on fallback."""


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
    """Read only the requested file inside the consuming process. Never evaluate it.

    Only API key names are consumed. The explicit process value (including an
    empty value) wins. Other lines cannot change endpoints or model settings.
    Error messages intentionally omit paths, input lines and parser details.
    """
    env=dict(os.environ if environ is None else environ)
    filename=env.get('RAIL_HOSTED_ENV_FILE')
    if not filename or 'RAIL_HOSTED_API_KEY' in env:
        return env
    values={}
    try:
        with Path(filename).open(encoding='utf-8') as stream:
            for line in stream:
                key,separator,value=line.strip().partition('=')
                if not separator or key.strip() not in ('RAIL_HOSTED_API_KEY','OPENAI_KEY'):
                    continue
                key,value=key.strip(),value.strip()
                if value[:1] in ('"',"'"):
                    if len(value)<2 or value[-1]!=value[0]:
                        raise ValueError()
                    value=value[1:-1]
                else:
                    value=value.split(' #',1)[0].rstrip()
                values[key]=value
    except (OSError,UnicodeError,ValueError):
        raise ModelUnavailable('RAIL_HOSTED_ENV_FILE could not be loaded') from None
    value=values.get('RAIL_HOSTED_API_KEY',values.get('OPENAI_KEY'))
    if value is not None:
        env['RAIL_HOSTED_API_KEY']=value
    return env


def profile_from_environment(name, *, settings=None, record=None, environ=None):
    """One composition path for CLI, qualification and browser runtime hosts."""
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
    return dict(budget_scope=scope,scope_cap_micro_usd=cap,run_cap_micro_usd=min(cap,100000 if scope in ('b-xchain-live','b-xweb-live') else 20000))


def rate_card_from_config(path=None):
    path=Path(path) if path else Path(__file__).resolve().parents[3]/'config/models/gpt-6-luna.rate.json'
    rate=json.loads(path.read_text())
    rate.pop('verified_on')
    rate['valid_from']=datetime.now(UTC).isoformat()
    return rate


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
