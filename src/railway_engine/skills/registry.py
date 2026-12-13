"""Fail-closed, local-only skill registry and content/version pins."""
from dataclasses import dataclass
from functools import lru_cache
import hashlib
import json
from pathlib import Path
from types import MappingProxyType

from jsonschema import Draft202012Validator

from . import handlers

ROOT = Path(__file__).resolve().parents[3]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def local_file(folder, name):
    target = folder / name
    if not target.resolve().is_relative_to(folder.resolve()) or target.is_symlink() or not target.is_file():
        raise ValueError('Skill file must be a local regular file: ' + name)
    return target


@dataclass(frozen=True)
class Skill:
    manifest: dict
    digest: str
    instructions: str
    recipes: tuple = ()

    @property
    def id(self): return self.manifest['id']

    @property
    def version(self): return self.manifest['version']

    @property
    def operations(self): return tuple(self.manifest.get('operations', ()))

    @property
    def rules(self): return tuple(self.manifest.get('rules', ()))

    @property
    def pins_sha256(self): return self.digest


@dataclass(frozen=True)
class Registry:
    skills: dict
    digest: str

    @property
    def active(self):
        return {key: value for key, value in self.skills.items() if value.manifest['status'] == 'active'}


def _contract_files(root, allowed):
    """Hash each named tool contract and its transitive local schema references."""
    result = {}
    def visit(path):
        key = path.relative_to(root).as_posix()
        if key in result: return
        if not path.resolve().is_relative_to((root / 'contracts').resolve()):
            raise ValueError('Nonlocal tool schema reference')
        data = path.read_bytes()
        result[key] = hashlib.sha256(data).hexdigest()
        def walk(node):
            if isinstance(node, dict):
                if '$ref' in node:
                    ref = node['$ref'].split('#')[0]
                    if ref:
                        prefix = 'https://railway.invalid/contracts/'
                        if not ref.startswith(prefix): raise ValueError('Nonlocal tool schema reference')
                        visit(root / 'contracts' / ref.removeprefix(prefix))
                for value in node.values(): walk(value)
            elif isinstance(node, list):
                for value in node: walk(value)
        walk(json.loads(data))
    for name in allowed:
        for suffix in ('model', 'host'):
            visit(root / 'contracts/tools' / f'{name}.{suffix}.schema.json')
    return result


def load_registry(root=ROOT, *, check_versions=True):
    root = Path(root)
    folder = root / 'config/skills'
    schema = json.loads((root / 'contracts/schema/skill.schema.json').read_text())
    validator = Draft202012Validator(schema)
    profiles = json.loads((root / 'contracts/tools/profiles.json').read_text())
    policy = json.loads((root / 'config/evaluation/defense.json').read_text())['limits']
    roles = json.loads((root / 'config/roles.yaml').read_text())['roles']
    skills = {}
    for child in folder.iterdir():
        if child.is_dir() and not (child / 'skill.yaml').is_file():
            raise ValueError('Missing skill manifest: ' + child.name)
    for path in sorted(folder.glob('*/skill.yaml')):
        if path.parent.is_symlink(): raise ValueError('Skill folder must be local')
        manifest = json.loads(local_file(path.parent, path.name).read_text())
        validator.validate(manifest)
        ident = manifest['id']
        if ident != path.parent.name or ident in skills: raise ValueError('Skill id/folder mismatch or duplicate')
        legacy = manifest['schema_version'] == 'skill/1'
        requires = manifest['requires']
        if (not set(requires['evidence']) <= {'statistics','documents'}
                or not set(requires['model']) <= {'named_tools','forced_plan'}):
            raise ValueError('Unknown structural skill requirement')
        names = [manifest['handler']['validator'], *manifest['handler']['done_checks']]
        if legacy: names.insert(0, manifest['handler']['binder'])
        if manifest['status'] != 'disabled':
            for name in names: handlers.resolve(name)
        if manifest['status'] == 'active' and set(names) & handlers.UNIMPLEMENTED:
            raise ValueError('Cannot activate unimplemented draft handlers')
        if legacy and manifest['status'] == 'active':
            expected = handlers.E1_CONSTRAINTS.get(manifest['handler']['binder'])
            if expected is None: raise ValueError('E1 binder has no compatibility constraints')
            presets, source_text, writes = expected
            if (manifest['widgets']['presets'] != presets
                    or manifest['safety'] != dict(source_text=source_text, writes=writes, approval='saved_work' if writes=='widget' else 'none')
                    or manifest['tools']['first'] is not None):
                raise ValueError('E1 requires existing host write/preset/first-tool behavior')
        tools = manifest['tools']
        if not set(tools['allowed']) <= set(profiles[tools['profile']]): raise ValueError('Tool outside skill profile')
        if tools['first'] is not None and tools['first'] not in tools['allowed']: raise ValueError('First tool is not allowed')
        if not set(tools['notes']) <= set(tools['allowed']): raise ValueError('Notes name an unoffered tool')
        limits = manifest['limits']
        for key in ('model_calls', 'tool_calls', 'output_tokens', 'deadline_s'):
            if limits[key] > policy[key]: raise ValueError('Skill limit exceeds global policy: ' + key)
        role = limits['role']
        if role is not None and role not in roles: raise ValueError('Unknown model role')
        host_web = (not legacy and tools['profile'] == 'web' and tools['allowed'] == ['web_search']
                    and manifest['requires']['network'] == 'web' and not manifest['requires']['model'])
        if role is None and (limits['model_calls'] or limits['output_tokens'] or (tools['allowed'] and not host_web)):
            raise ValueError('Host-only skill cannot offer model tools')
        if role is not None and limits['output_tokens'] > roles[role]['max_output_tokens']:
            raise ValueError('Skill output exceeds role cap')
        phase_settings = {}
        for phase, phase_role in manifest.get('phase_roles', {}).items():
            if phase_role not in roles: raise ValueError('Unknown phase role')
            if limits['output_tokens'] > roles[phase_role]['max_output_tokens']:
                raise ValueError('Skill output exceeds phase role cap')
            phase_settings[phase] = roles[phase_role]
        if limits.get('active_ms', 0) > limits['deadline_s'] * 1000: raise ValueError('Active budget exceeds deadline')
        files = {}
        def read(name, max_chars):
            raw = local_file(path.parent, name).read_bytes()
            text = raw.decode('utf-8')
            if text.startswith('# UNUSED:'): raise ValueError('Unused skill instructions')
            if len(text) > max_chars: raise ValueError('Skill instruction/reference token estimate exceeds cap')
            files[name] = hashlib.sha256(raw).hexdigest()
            return text
        instructions = read(manifest['instructions'], 1600) if manifest['instructions'] else ''
        if ident == 'explain-change':
            read('terms.json', 12000)  # Reviewed search/relevance terms are version-pinned, never prompt instructions.
        if ident == 'statistics':
            read('answer-policy.json', 12000)  # Host-only navigation and context declarations.
        for ref in manifest['references']:
            # References are not assembled in E1; permitting them would change a prefix.
            read(ref['file'], 600)
        if manifest['references']: raise ValueError('Conditional references require a later migration step')
        if sum(len(v) for v in tools['notes'].values()) > 2400: raise ValueError('Tool notes exceed token estimate cap')
        recipes = []
        for name in manifest.get('recipes', []):
            card = json.loads(read(name, 12000))
            if not isinstance(card.get('asks'), list) or not card['asks']:
                raise ValueError('Recipe must reference Ask files')
            examples = []
            for ask in card['asks']:
                example = json.loads(read(ask, 16000))
                examples.append({key:example[key] for key in ('steps','outputs','measures','references') if key in example})
            card = card | {'examples': examples}
            recipes.append(card)
        inputs = dict(manifest=manifest, files=files, tools=_contract_files(root, tools['allowed']))
        if not legacy:
            rule_files = {pack: hashlib.sha256(local_file(root / 'config/rules', pack + '.yaml').read_bytes()).hexdigest()
                          for pack in manifest['rules']}
            inputs.update(rules=rule_files, phase_roles=phase_settings)
        sha = digest(inputs)
        skills[ident] = Skill(manifest, sha, instructions, tuple(recipes))
    if not skills: raise ValueError('Empty skill registry')
    for skill in skills.values():
        if not set(skill.manifest['chain']['may_follow']) <= set(skills): raise ValueError('Unknown chained skill')
    if check_versions:
        pins = json.loads((folder / 'versions.json').read_text())
        if set(pins) - set(skills): raise ValueError('Missing pinned skill bundle')
        for ident, skill in skills.items():
            if pins.get(ident, {}).get(skill.version) != skill.digest:
                raise ValueError('Changed skill digest requires a new version and pin: ' + ident)
    # Legacy trigger fields are historical metadata, never routing authority.
    return Registry(MappingProxyType(skills), digest({k: v.digest for k, v in skills.items()}))


@lru_cache(maxsize=1)
def default_registry():
    return load_registry()
