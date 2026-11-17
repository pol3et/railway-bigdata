"""Local rule packs and schema are content hashed and version pinned."""
from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
from types import MappingProxyType

from jsonschema import Draft202012Validator
import yaml

from .checks import REPAIRS, SAFE_REPAIRS, validate_parameters
from .types import Repair, RatioPair


ROOT = Path(__file__).resolve().parents[3]


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class Rule:
    id: str
    stage: str
    severity: str
    check: str
    params: dict
    model_message: str
    user_sentence: str
    repairs: tuple[Repair, ...]
    caveat: str | None
    severity_by_operation: dict = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Pack:
    id: str
    version: str
    digest: str
    rules: tuple[Rule, ...]


@dataclass(frozen=True, slots=True)
class Registry:
    packs: dict
    rules: tuple[Rule, ...]
    digest: str
    denominators: tuple = ()
    ratio_pairs: tuple[RatioPair, ...] = ()


def _declarations(root, folder):
    documents, schemas = {}, {}
    for name in ('denominators', 'ratio-pairs'):
        path = folder / (name+'.json')
        if path.is_symlink() or not path.is_file():
            raise ValueError('Rule declarations must be local regular files: '+name)
        schema = json.loads((root / 'contracts/schema' / ('rule-'+name+'.schema.json')).read_text())
        Draft202012Validator.check_schema(schema)
        document = json.loads(path.read_text())
        Draft202012Validator(schema).validate(document)
        documents[name], schemas[name] = document, schema
    return documents, schemas


def load_registry(root=ROOT, *, check_versions=True):
    root = Path(root)
    folder = root / 'config/rules'
    schema = json.loads((root / 'contracts/schema/rule.schema.json').read_text())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    declarations, declaration_schemas = _declarations(root, folder)
    packs, rules, identifiers = {}, [], set()
    for path in sorted(folder.glob('*.yaml')):
        if path.is_symlink() or not path.is_file() or not path.resolve().is_relative_to(folder.resolve()):
            raise ValueError('Rule pack must be a local regular file: ' + path.name)
        manifest = yaml.safe_load(path.read_text())
        validator.validate(manifest)
        ident = manifest['id']
        if ident != path.stem or ident in packs:
            raise ValueError('Rule pack id/file mismatch or duplicate')
        pack_rules = []
        for item in manifest['rules']:
            if item['id'] in identifiers:
                raise ValueError('Duplicate rule id: ' + item['id'])
            identifiers.add(item['id'])
            validate_parameters(item['check'], item['params'])
            if not set(item['repairs']) <= REPAIRS:
                raise ValueError('Unknown rule repair generator')
            auto_fix = item['auto_fix']
            if auto_fix != 'none' and (auto_fix not in SAFE_REPAIRS or auto_fix not in item['repairs']):
                raise ValueError('Rule auto_fix must name an offered safe repair')
            overrides = item.get('severity_by_operation', {})
            if overrides and (item['id'] != 'P-PER-2' or item['check'] != 'published_endpoints'
                              or item['severity'] != 'block'):
                raise ValueError('Only P-PER-2 may warn for missing change endpoints')
            rule = Rule(item['id'], item['stage'], item['severity'], item['check'],
                        MappingProxyType(item['params']), item['model_message'], item['user_sentence'],
                        tuple(Repair(name, name == auto_fix) for name in item['repairs']), item['caveat'],
                        MappingProxyType(overrides))
            pack_rules.append(rule)
            rules.append(rule)
        sha = digest(dict(manifest=manifest, schema=schema,
                          declarations=declarations, declaration_schemas=declaration_schemas))
        packs[ident] = Pack(ident, manifest['version'], sha, tuple(pack_rules))
    if not packs:
        raise ValueError('Empty rule registry')
    if check_versions:
        path = folder / 'versions.json'
        if not path.is_file() or path.is_symlink():
            raise ValueError('Missing local rule version pins')
        pins = json.loads(path.read_text())
        if set(pins) - set(packs):
            raise ValueError('Missing pinned rule pack')
        for ident, pack in packs.items():
            if pins.get(ident, {}).get(pack.version) != pack.digest:
                raise ValueError('Changed rule digest requires a new version and pin: ' + ident)
    return Registry(MappingProxyType(packs), tuple(rules), digest({key: pack.digest for key, pack in packs.items()}),
                    tuple((v['kind'], v['binding_id']) for v in declarations['denominators']['bindings']),
                    tuple(RatioPair(**v) for v in declarations['ratio-pairs']['pairs']))
