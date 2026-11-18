"""Small data-table adapter; A1 owns production territory and country-set files."""
import json
from copy import deepcopy
from pathlib import Path
from railway_engine.catalogue.service import normalize

ROOT = Path(__file__).resolve().parents[3]


def native_aggregate_scope(ask, aggregate_ids):
    """Repair exact ID placement; member sets and comparison references stay put."""
    value = deepcopy(ask)
    if not aggregate_ids:
        return value
    group = value.get('geo_set')
    if group and group['id'] in aggregate_ids:
        if group['id'] not in {g['id'] for g in value['geos']}:
            value['geos'].append(group)
        value['geo_set'] = None
    refs = value.get('references', [])
    if not value.get('geos') and not value.get('geo_set') and refs and all(g['id'] in aggregate_ids for g in refs):
        value['geos'], value['references'] = refs, []
    native = {g['id'] for g in value.get('geos', []) if g['id'] in aggregate_ids}
    for requested in value.get('requested', []):
        moved = [g for g in requested['references'] if g in native]
        requested['references'] = [g for g in requested['references'] if g not in native]
        requested['geos'] = list(dict.fromkeys([*requested['geos'], *moved]))
    return value


class ReferenceData:
    @classmethod
    def from_lookup(cls, lookup):
        """Use only the turn's copied lookup assets; never reopen config files."""
        obj = cls.__new__(cls)
        obj.territories = deepcopy(lookup.data['territories'])
        obj.sets = deepcopy(lookup.data['geo_sets'])
        obj.geographies = deepcopy(lookup.data['geographies']['geographies'])
        return obj

    def __init__(self, *, territories=None, sets=None, root=ROOT):
        folder = root / 'config/catalogue'
        path = folder / 'territories.json'
        self.territories = territories if territories is not None else (json.loads(path.read_text()) if path.exists() else {'territories': []})
        path = folder / 'geo-sets.json'
        self.sets = sets if sets is not None else (json.loads(path.read_text()) if path.exists() else {})
        self.geographies = json.loads((folder/'geographies.json').read_text())['geographies']

    def is_aggregate(self, geo):
        return any(g['code'] == geo and not g.get('iso') for g in self.geographies)

    def native_aggregate_scope(self, ask):
        """Repair field placement of exact catalogue aggregate IDs, not prose.

        A published geography is never a member-set identifier. A references-
        only lookup likewise selects those native cells. References alongside
        countries (including share denominators) retain their original role.
        """
        return native_aggregate_scope(ask, {g['code'] for g in self.geographies if not g.get('iso')})

    def label(self, geo):
        return next((g['names']['en'][0] for g in self.geographies if g['code'] == geo), geo)

    def exact_territories(self, heard):
        return [g for g in self.territories['territories'] if normalize(heard) in
                {normalize(t) for group in ('names','aliases') for names in g.get(group,{}).values()
                 for t in (names if isinstance(names,list) else [names])} | {normalize(g['code'])}]

    def members(self, ident, period):
        groups = self.sets.get('groups', self.sets.get('sets', []))
        if isinstance(groups, dict): groups = [dict(v, id=k) for k,v in groups.items()]
        group = next((g for g in groups if g.get('id', g.get('key')) == ident), None)
        if group is None: raise ValueError('Unknown country set: ' + ident)
        seen = set()
        while group.get('mode') == 'reference':
            if group['id'] in seen: raise ValueError('Cyclic country set reference')
            seen.add(group['id'])
            group = next((g for g in groups if g['id'] == group['composition']), None)
            if group is None: raise ValueError('Missing country set composition')
        return sorted(m if isinstance(m,str) else m.get('geo',m.get('code')) for m in group['members']
                      if isinstance(m,str) or (m.get('from','0000') <= period <= (m.get('to') or '9999')))
