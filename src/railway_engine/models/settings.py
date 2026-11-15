"""Versioned, public role settings. Never loads credential files."""
from dataclasses import dataclass, field
import json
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
