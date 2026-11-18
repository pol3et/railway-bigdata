"""One selected bundle passed to existing loops without rewriting instructions."""
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import time

from .handlers import resolve
from .selection import Selection


@dataclass(frozen=True)
class SkillRun:
    selection: Selection

    def __post_init__(self):
        if self.selection.skill.manifest['status'] != 'active':
            raise ValueError('Only active skills may run')

    @property
    def skill(self): return self.selection.skill

    @property
    def instructions(self): return self.skill.instructions

    @property
    def tools(self): return tuple(self.skill.manifest['tools']['allowed'])

    @property
    def limits(self): return self.skill.manifest['limits']

    @property
    def binder(self):
        name = self.skill.manifest['handler'].get('binder')
        return resolve(name) if name is not None else None

    @property
    def validator(self): return resolve(self.skill.manifest['handler']['validator'])

    @property
    def checks(self): return {name: resolve(name) for name in self.skill.manifest['handler']['done_checks']}

    @property
    def prompt_version(self): return f'skill:{self.skill.id}@{self.skill.version}'

    def phase_role(self, phase=None):
        if phase is None: return self.limits['role']
        roles = self.skill.manifest.get('phase_roles', {})
        if phase not in roles: raise ValueError('Unknown skill phase')
        return roles[phase]

    def definitions(self, names=None):
        if self.limits['role'] is None:
            if self.tools or names:
                raise ValueError('Host-only skills cannot expose model tools')
            return []
        if self.skill.manifest['schema_version'] == 'skill/2':
            from railway_engine.ask.wire import plan_tools
            operations = self.skill.operations
            if self.skill.id == 'refusal':
                # These Asks are proposals for the destination statistics skill;
                # refusal itself has no executable operations.
                from .registry import default_registry
                operations = default_registry().skills['statistics'].operations
            definitions = [tool for tool in plan_tools(operations) if tool['name'] in self.tools]
            if names is None: return definitions
            if not set(names) <= {t['name'] for t in definitions}: raise ValueError('Tool outside planning phase')
            return [t for t in definitions if t['name'] in names]
        from railway_engine.runtime.loop.service import definitions
        names = self.tools if names is None else names
        if not set(names) <= set(self.tools): raise ValueError('Tool outside selected skill')
        tools = definitions(names)
        for tool in tools:
            if tool['name'] in self.skill.manifest['tools']['notes']:
                tool['description'] = self.skill.manifest['tools']['notes'][tool['name']]
        return tools

    def record(self):
        return dict(selection=self.selection.entry(), prompt_profile=self.skill.manifest['tools']['profile'],
                    budget_profile='standard', prompt_manifest_version=self.selection.registry_digest)


async def bind_run(ports, context, skill_run):
    # Refining statistics to lookup must never renew the turn's deadline.
    if not hasattr(ports, '_skill_started'):
        ports._skill_started = time.monotonic()
    cap = ports._skill_started + skill_run.limits['deadline_s']
    ports.deadline = min(getattr(ports, 'deadline', cap), cap)
    if hasattr(ports, 'expires_at'):
        ports.expires_at = min(ports.expires_at,
            (datetime.now(UTC)+timedelta(seconds=max(0,ports.deadline-time.monotonic()))).isoformat())
    ports.skill_run = skill_run
    if hasattr(ports, 'select_skill'):
        await ports.select_skill(context, skill_run)
    return skill_run


async def standalone_run(ports, context, ident):
    from .registry import default_registry
    registry = default_registry()
    run = SkillRun(Selection(registry.skills[ident], registry.digest, ident, 'direct', 'standalone'))
    return await bind_run(ports, context, run)
