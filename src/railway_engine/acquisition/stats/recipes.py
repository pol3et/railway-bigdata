"""Bounded reviewed acquisition configuration; no executable discovery rules.

Version 1 admits explicit GET resources only. Metadata references are reviewed
and expanded before acquisition; decoding never resolves network references.
"""
from dataclasses import dataclass
import json
import re
from urllib.parse import urlencode, urlsplit, urlunsplit
from uuid import UUID

from .common import SchemaDrift, digest
from .registry import Profile

MAX_BYTES = 8 * 1024 * 1024


def _keys(value, required, optional=()):
    if (not isinstance(value, dict) or not set(required.split()) <= set(value)
            or set(value) - set(required.split()) - set(optional)):
        raise SchemaDrift('Invalid acquisition configuration keys')


def _sha(value):
    return isinstance(value, str) and re.fullmatch('[0-9a-f]{64}', value)


def _url(value):
    if (not isinstance(value, str) or len(value) > 2000 or '\\' in value
            or any(ord(c) <= 32 or ord(c) == 127 for c in value)):
        raise SchemaDrift('Invalid acquisition URL')
    p = urlsplit(value)
    if (p.scheme != 'https' or not p.hostname or p.username or p.password
            or p.fragment or p.port not in (None, 443)):
        raise SchemaDrift('Acquisition requires an explicit HTTPS resource')
    return p


def request_url(request):
    p = _url(request['url'])
    host = p.hostname.encode('idna').decode('ascii').lower().rstrip('.')
    netloc = ('[' + host + ']' if ':' in host else host) + (f':{p.port}' if p.port is not None else '')
    return urlunsplit((p.scheme, netloc, p.path or '/',
                      '&'.join(filter(None, (p.query, urlencode(request['params'])))), ''))


@dataclass(frozen=True)
class Recipe:
    _canonical: str

    @classmethod
    def from_config(cls, config, profile):
        _keys(config, 'schema_version source dataset profile_digest discovery refresh completeness requests', ('sdmx',))
        if (config['schema_version'] != 'statistics-recipe/1' or config['discovery'] != 'explicit'
                or config['dataset'] != profile.config['dataset']
                or config['profile_digest'] != profile.full_digest
                or config['completeness'] != profile.config['completeness']):
            raise SchemaDrift('Recipe/profile binding mismatch')
        source = config['source']
        _keys(source, 'source_id source_key publisher home_url')
        if str(UUID(source['source_id'])) != source['source_id']:
            raise SchemaDrift('Invalid source identity')
        for key in ('source_key', 'publisher'):
            if not isinstance(source[key], str) or not 1 <= len(source[key]) <= 120:
                raise SchemaDrift('Invalid source label')
        _url(source['home_url'])
        _keys(config['refresh'], 'strategy scope')
        if config['refresh']['strategy'] not in ('manual', 'external') or config['refresh']['scope'] != 'dataset':
            raise SchemaDrift('Unsupported refresh scope')
        requests = config['requests']
        if not isinstance(requests, list) or not 1 <= len(requests) <= 32:
            raise SchemaDrift('Invalid acquisition request bound')
        for r in requests:
            _keys(r, 'item_key role url params media_types sha256')
            if not isinstance(r['item_key'], str) or not re.fullmatch(r'[a-zA-Z0-9_.:-]{1,120}', r['item_key']):
                raise SchemaDrift('Invalid request key')
            if r['role'] not in ('data', 'structure', 'codes'):
                raise SchemaDrift('Unsupported metadata role')
            _url(r['url'])
            if (not isinstance(r['params'], dict) or len(r['params']) > 32 or
                    any(not isinstance(k, str) or not isinstance(v, str) or len(k) > 120 or len(v) > 2000
                        for k, v in r['params'].items())):
                raise SchemaDrift('Invalid request parameters')
            media = r['media_types']
            if (not isinstance(media, list) or not 1 <= len(media) <= 8 or
                    any(not isinstance(m, str) or not re.fullmatch(r'[a-z0-9.+-]+/[a-z0-9.+-]+', m) for m in media)):
                raise SchemaDrift('Explicit media types required')
            if r['sha256'] is not None and not _sha(r['sha256']):
                raise SchemaDrift('Invalid dependency hash')
        if len({r['item_key'] for r in requests}) != len(requests):
            raise SchemaDrift('Duplicate acquisition request')
        data = [r for r in requests if r['role'] == 'data']
        if len(data) != 1 or data[0]['item_key'] != config['dataset'] + ':data':
            raise SchemaDrift('Exactly one dataset data request required')
        metadata = [r['sha256'] for r in requests if r['role'] != 'data']
        if None in metadata or set(metadata) != set(profile.config['metadata_hashes']):
            raise SchemaDrift('Exact pinned metadata dependencies required')
        if profile.config['decoder']['family'] == 'sdmx':
            _keys(config.get('sdmx'), 'dataflow structure')
            for identity in config['sdmx'].values():
                _keys(identity, 'agency id version')
                if any(not isinstance(v, str) or not 1 <= len(v) <= 120 for v in identity.values()):
                    raise SchemaDrift('Explicit SDMX identities required')
            if not metadata:
                raise SchemaDrift('SDMX metadata required')
        elif 'sdmx' in config:
            raise SchemaDrift('SDMX identity on a non-SDMX recipe')
        return cls(json.dumps(config, sort_keys=True, separators=(',', ':'), ensure_ascii=False))

    @property
    def config(self):
        return json.loads(self._canonical)

    @property
    def full_digest(self):
        return digest(self.config)

    @property
    def hosts(self):
        urls = [self.config['source']['home_url'], *[r['url'] for r in self.config['requests']]]
        return sorted({urlsplit(request_url(dict(url=u, params={}))).hostname for u in urls})

    def discover(self):
        from .adapter import item
        return [item(r['item_key'], r['url'], r['params'], r['media_types'][0])
                for r in self.config['requests']]


def media_policy(recipes):
    """Exceptions apply only to each reviewed source and final request URL."""
    allowed = {}
    for recipe in recipes:
        for r in recipe.config['requests']:
            key = (recipe.config['source']['source_key'], request_url(r))
            allowed.setdefault(key, set()).update(r['media_types'])
    def accepted(source_key, url):
        try:
            target = request_url(dict(url=url, params={}))
        except (ValueError, UnicodeError):
            return set()
        return set(allowed.get((source_key, target), ()))
    return accepted


def validate_package(package):
    _keys(package, 'schema_version profile recipe captures')
    if package['schema_version'] != 'statistics-import/1':
        raise SchemaDrift('Unsupported statistics import version')
    profile = Profile.from_config(package['profile'])
    recipe = Recipe.from_config(package['recipe'], profile)
    requests = {r['item_key']: r for r in recipe.config['requests']}
    captures = package['captures']
    if not isinstance(captures, list) or len(captures) != len(requests):
        raise SchemaDrift('Missing or duplicate import captures')
    for c in captures:
        _keys(c, 'item_key sha256 byte_count media_type')
        r = requests.get(c['item_key'])
        if (r is None or not _sha(c['sha256']) or type(c['byte_count']) is not int
                or not 0 < c['byte_count'] <= MAX_BYTES or c['media_type'] not in r['media_types']
                or (r['sha256'] is not None and c['sha256'] != r['sha256'])):
            raise SchemaDrift('Import capture differs from recipe')
    by_key = {c['item_key']: c for c in captures}
    if set(by_key) != set(requests):
        raise SchemaDrift('Missing or duplicate import captures')
    return recipe, profile, by_key


def decode_recipe(data, bundle, profile, recipe):
    """Resolve reviewed SDMX references entirely inside the retained bundle."""
    from .registry import decode
    from .parser import xml_root

    Recipe.from_config(recipe.config, profile)
    # Registry verifies every metadata hash before any interpretation.
    batch = decode(data, bundle, profile)
    if 'sdmx' not in recipe.config:
        return batch
    nodes = [n for raw in bundle.values() for n in xml_root(raw).iter()]
    local = lambda n: n.tag.split('}')[-1]

    def find(kind, identity):
        found = [n for n in nodes if local(n) == kind and all(n.get(k) == v for k, v in identity.items())]
        if len(found) != 1:
            raise SchemaDrift('Missing or ambiguous retained SDMX ' + kind)
        return found[0]

    def identity(value):
        return dict(agencyID=value['agency'], id=value['id'], version=value['version'])

    expected = recipe.config['sdmx']
    flow = find('Dataflow', identity(expected['dataflow']))
    refs = [n for n in flow.iter() if local(n) == 'Ref' and n.get('class') == 'DataStructure']
    if len(refs) != 1 or any(refs[0].get(k) != v for k, v in identity(expected['structure']).items()):
        raise SchemaDrift('Dataflow references a different DSD')
    dsd = find('DataStructure', identity(expected['structure']))
    dimensions = [n for n in dsd.iter() if local(n) in ('Dimension', 'TimeDimension')]
    if [n.get('id') for n in dimensions] != [d['name'] for d in profile.config['dimensions']] + [profile.config['period']['column']]:
        raise SchemaDrift('DSD dimension order differs from profile')
    for ref in (n for n in dsd.iter() if local(n) == 'Ref'):
        kind = ref.get('class')
        if kind == 'Codelist':
            find(kind, {k: ref.get(k) for k in ('agencyID', 'id', 'version')})
        elif kind == 'Concept':
            scheme = find('ConceptScheme', dict(agencyID=ref.get('agencyID'),
                          id=ref.get('maintainableParentID'), version=ref.get('maintainableParentVersion')))
            if len([n for n in scheme if local(n) == 'Concept' and n.get('id') == ref.get('id')]) != 1:
                raise SchemaDrift('Unresolved retained SDMX concept')
        elif kind is None and set(ref.attrib) == {'id'} and ref.get('id') in {
            n.get('id') for n in dsd.iter() if local(n) == 'PrimaryMeasure'
        }:
            pass  # AttributeRelationship references the DSD's own measure.
        else:
            raise SchemaDrift('Unsupported retained SDMX reference')
    for dim in dimensions:
        refs = [n for n in dim.iter() if local(n) == 'Ref' and n.get('class') == 'Codelist']
        if len(refs) > 1:
            raise SchemaDrift('Ambiguous dimension representation')
        if not refs:
            continue
        codes = {n.get('id') for n in find('Codelist', {k: refs[0].get(k) for k in ('agencyID', 'id', 'version')})
                 if local(n) == 'Code'}
        if any(c.dimensions.get(dim.get('id'), c.period) not in codes for c in batch.cells):
            raise SchemaDrift('Data code not in retained codelist')
    return batch
