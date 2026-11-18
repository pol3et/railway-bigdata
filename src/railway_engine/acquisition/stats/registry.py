"""Trusted decoder registry and immutable, fully expanded profile snapshots.

Configuration is data. Only qualified decoder keys select executable code.
Compatibility identities are granted by complete profile hashes, never callers.
"""
import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from types import MappingProxyType

from jsonschema import Draft202012Validator

from .common import SchemaDrift, digest

ROOT = Path(__file__).with_name('profiles')


@lru_cache(maxsize=1)
def _locks():
    return json.loads((ROOT / 'compatibility-locks.json').read_text())


@lru_cache(maxsize=1)
def _validator():
    return Draft202012Validator(json.loads((ROOT / 'profile.schema.json').read_text()))


def _validate(config):
    errors = list(_validator().iter_errors(config))
    if errors:
        raise SchemaDrift('Invalid profile: ' + errors[0].message)
    decoder = config['decoder']
    if tuple(decoder[k] for k in ('family', 'wire_version', 'version')) not in DECODERS:
        raise SchemaDrift('Unqualified decoder version')
    if config['flag_policy'] == 'publisher-flags/2':
        if 'flag_rules' not in config or any(r['value_status'] is not None and r['missing_reason'] is not None
                                             for r in config['flag_rules'].values()):
            raise SchemaDrift('Explicit unambiguous flag rules required')
    elif 'flag_rules' in config:
        raise SchemaDrift('Flag rules require publisher-flags/2')
    header = config['table']['header']
    names = [d['name'] for d in config['dimensions']]
    if len(set(names)) != len(names) or not {'freq', 'unit', 'geo'} <= set(names):
        raise SchemaDrift('Unique dimensions with canonical freq/unit/geo required')
    columns = [d['column'] for d in config['dimensions'] if 'column' in d]
    columns += [v['column'] for v in config['values']]
    columns += config['flag_columns'] + config['attribute_columns']
    columns += config['locator']['key_columns'] + [config['period']['column']]
    columns += list(config['expected_columns'])
    if not set(columns) <= set(header):
        raise SchemaDrift('Profile refers to an unknown column')
    for value in config['values']:
        if not set(value['dimensions']) <= set(names) - {'freq'}:
            raise SchemaDrift('Value overrides an unknown or frequency dimension')
    if any(len(row) != len(header) for row in config['table']['title_rows']):
        raise SchemaDrift('Title row width differs from header')
    if config['period']['column'] not in config['locator']['key_columns']:
        raise SchemaDrift('Locator must include the native period column')
    # Every varying dimension must be addressable in raw evidence. Wide value
    # dimensions are selected by the focused column instead.
    if not {d['column'] for d in config['dimensions'] if 'column' in d} <= set(config['locator']['key_columns']):
        raise SchemaDrift('Locator omits a varying dimension')
    for rule in config['diagnostics']:
        if config['period']['frequency'] != 'A' or not set(rule['unit_order']) <= set(config['unit_multipliers']):
            raise SchemaDrift('Diagnostic requires annual periods and declared units')
    if config['key_encoding'] == 'legacy-dot/1' and names != ['freq', 'unit', 'geo']:
        raise SchemaDrift('Legacy keys require exactly three ordered dimensions')


@dataclass(frozen=True)
class Profile:
    _canonical: str

    def __post_init__(self):
        # Direct construction cannot bypass schema validation or normalization.
        config = json.loads(self._canonical)
        _validate(config)
        if digest(config) not in _locks():
            config['key_encoding'] = 'ordered-json/1'
            if config['flag_policy'] != 'publisher-flags/2':
                config['flag_policy'] = 'publisher-flags/1'
        object.__setattr__(self, '_canonical', json.dumps(config, sort_keys=True, separators=(',', ':'), ensure_ascii=False))

    @classmethod
    def from_config(cls, config):
        return cls(json.dumps(config, ensure_ascii=False))

    @property
    def config(self):
        return json.loads(self._canonical)

    @property
    def full_digest(self):
        return hashlib.sha256(self._canonical.encode()).hexdigest()

    @property
    def compatibility(self):
        return self.full_digest in _locks()

    @property
    def config_digest(self):
        return _locks().get(self.full_digest, {}).get('config_digest', self.full_digest)

    @property
    def processor_version(self):
        return _locks().get(self.full_digest, {}).get('processor_version', '2')


class ProfileRegistry:
    """Retain every revision; mutable dataset names cannot resolve ambiguity."""
    def __init__(self, configs):
        profiles = [Profile.from_config(config) for config in configs]
        self._digests = MappingProxyType({key: p for p in profiles for key in (p.full_digest, p.config_digest)})
        self._datasets = MappingProxyType({name: tuple(p for p in profiles if p.config['dataset'] == name)
                                          for name in {p.config['dataset'] for p in profiles}})

    def get(self, dataset):
        matches = self._datasets.get(dataset, ())
        if len(matches) != 1:
            raise SchemaDrift('Unknown or ambiguous dataset profile')
        return matches[0]

    def by_digest(self, identity):
        try:
            return self._digests[identity]
        except KeyError as exc:
            raise SchemaDrift('Unknown immutable profile digest') from exc

    def compatibility_profiles(self):
        return tuple({p.full_digest: p for p in self._digests.values() if p.compatibility}.values())


def _metadata(bundle, spec):
    expected = spec.config['metadata_hashes']
    # The unchanged legacy facade validates metadata separately in collect_slice.
    if bundle is None and spec.compatibility:
        return
    bundle = {} if bundle is None else bundle
    if set(bundle) != set(expected) or any(hashlib.sha256(data).hexdigest() != sha for sha, data in bundle.items()):
        raise SchemaDrift('Pinned metadata bundle changed or missing')


def decode(data, structure_bundle, spec):
    _metadata(structure_bundle, spec)
    config = spec.config
    decoder = config['decoder']
    key = tuple(decoder[k] for k in ('family', 'wire_version', 'version'))
    return DECODERS[key].decode(data, spec)


def resolve(data, spec, locator, window):
    """Explicit profile resolution, ready for PR 3's authorized API dispatch."""
    decoder = spec.config['decoder']
    key = tuple(decoder[k] for k in ('family', 'wire_version', 'version'))
    return DECODERS[key].resolve(data, spec, locator, window)


from . import tabular  # trusted static import, never a config-supplied module

DECODERS = MappingProxyType({('tabular', 'csv', '1'): tabular,
                            ('sdmx', 'csv-1.0', '1'): tabular})
PROFILES = ProfileRegistry(json.loads(path.read_text()) for path in sorted((ROOT / 'compatibility').glob('*.json')))


def get_profile(dataset):
    return PROFILES.get(dataset)
