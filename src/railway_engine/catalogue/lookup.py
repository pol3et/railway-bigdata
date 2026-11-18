"""Candidate retrieval and country coverage over a frozen catalogue.

No candidate is selected by retrieval. The same NFKC/exact/trigram ranker is
used for every kind and language. Membership and binding choice are typed data.
"""
from copy import deepcopy
import json
from pathlib import Path
import unicodedata

from railway_engine.calculations.contracts import validator
from .service import Catalogue, CatalogueError, normalize, periods

ROOT = Path(__file__).resolve().parents[3]
KINDS = ('metric', 'geo', 'geo_set', 'publisher')


def load_lookup_data():
    data = {key: json.loads((ROOT / 'config/catalogue' / filename).read_text())
        for key, filename in [('territories', 'territories.json'), ('geo_sets', 'geo-sets.json'),
                              ('geographies', 'geographies.json')]}
    validator('schema/catalogue-territories.schema.json').validate(data['territories'])
    validator('schema/catalogue-geo-sets.schema.json').validate(data['geo_sets'])
    return data


def trigrams(text):
    padded = '  ' + normalize(text) + ' '
    return {padded[i:i + 3] for i in range(len(padded) - 2)}


def rank_term(text, term, language, term_type, source):
    query, name = normalize(text), normalize(term)
    # Two-letter identifiers are case-sensitive after NFKC (AT != at).
    code_exact = (unicodedata.normalize('NFKC', text).strip() == term
                  if len(term) == 2 else query == name)
    exact = code_exact if term_type == 'code' else query == name
    left, right = trigrams(text), trigrams(term)
    score = 2 * len(left & right) / (len(left) + len(right))
    match = 'exact_' + term_type if exact else 'inflected_or_similar'
    evidence = dict(match=match, term=term, lang=language, source=source,
                    similarity=None if exact else round(score, 6))
    priority = {'exact_code': 0, 'exact_name': 1, 'exact_alias': 2, 'inflected_or_similar': 3}
    return (priority[match], -score, name, language, source, term), evidence


class CatalogueLookup:
    """Small pure interface for tools and the Ask compiler.

    Runtime snapshots carry lookup_data; explicit offline callers may use the
    reviewed config. Copy inputs so later caller mutations cannot change results.
    """
    def __init__(self, snapshot, *, require_pinned=False):
        self.snapshot = deepcopy(snapshot)
        self.cat = Catalogue(self.snapshot)
        self.data = self.snapshot.get('lookup_data')
        if self.data is None:
            if require_pinned:
                raise CatalogueError('DEFERRED_FEATURE', 'Lookup data was not pinned in this snapshot')
            self.data = load_lookup_data()
        self.geographies = {g['code']: g for g in self.data['geographies']['geographies']}
        self.territories = {t['code']: t for t in self.data['territories']['territories']}
        self.sets = {s['id']: s for s in self.data['geo_sets']['sets']}
        self.country_codes = {g['code'] for g in self.geographies.values() if g['iso'] is not None}
        self.country_codes.update(t['catalogue_code'] or t['code'] for t in self.territories.values())
        self.iso_codes = {t['code']: t['catalogue_code'] or t['code'] for t in self.territories.values()}
        for group in self.sets.values():
            if (group['mode'] == 'fixed' and not set(group['members']) <= self.country_codes
                    or group['mode'] == 'reference' and group['composition'] not in self.sets):
                raise CatalogueError('INVALID_GEO_SET')

    def catalogue_search(self, text, kind):
        if not isinstance(text, str) or not normalize(text) or len(text) > 240 or kind not in KINDS:
            raise CatalogueError('INVALID_CATALOG_REQUEST')
        entries = {}

        def add(key, label, held, term, lang, term_type, source):
            rank, evidence = rank_term(text, term, lang, term_type, source)
            if key not in entries or rank < entries[key][0]:
                entries[key] = (rank, dict(id=key, label=label, held=held, evidence=evidence))

        if kind == 'geo':
            for t in self.territories.values():
                key = t['catalogue_code'] or t['code']
                label = t['names']['en']
                add(key, label, t['held'], key, 'und', 'code', 'cldr')
                add(key, label, t['held'], t['code'], 'und', 'code', 'cldr')
                for lang, name in t['names'].items():
                    add(key, label, t['held'], name, lang, 'name', 'cldr')
                for lang, aliases in t['aliases'].items():
                    for alias in aliases:
                        add(key, label, t['held'], alias, lang, 'alias', 'cldr')
            for g in self.geographies.values():
                label = g['names']['en'][0]
                add(g['code'], label, True, g['code'], 'und', 'code', 'catalogue')
                for lang, names in g['names'].items():
                    for i, name in enumerate(names):
                        add(g['code'], label, True, name, lang, 'name' if i == 0 else 'alias', 'catalogue')
        elif kind == 'metric':
            for m in self.cat.metrics.values():
                add(m['metric_key'], m['label'], True, m['metric_key'], 'und', 'code', 'catalogue')
                add(m['metric_key'], m['label'], True, m['label'], 'en', 'name', 'catalogue')
        elif kind == 'publisher':
            for b in self.cat.bindings.values():
                for term, lang, term_type in [(b['publisher_id'], 'und', 'code'), (b['publisher_label'], 'en', 'name')]:
                    add(b['publisher_id'], b['publisher_label'], True, term, lang, term_type, 'catalogue')
        else:
            for s in self.sets.values():
                add(s['id'], s['label'], True, s['id'], 'und', 'code', 'geo_sets')
                add(s['id'], s['label'], True, s['label'], 'en', 'name', 'geo_sets')
                for lang, names in s['names'].items():
                    for name in names:
                        add(s['id'], s['label'], True, name, lang, 'alias', 'geo_sets')
        for t in self.cat.terms:
            target = t['target_key']
            if t['target_kind'] == {'geo': 'code'}.get(kind, kind) and target in entries:
                candidate = entries[target][1]
                term_type = 'code' if t['term'] == target else 'alias'
                add(target, candidate['label'], candidate['held'], t['term'], t['language'], term_type, 'catalogue')
        return [candidate for _, candidate in sorted(entries.values(), key=lambda e: (e[0], e[1]['id']))[:8]]

    def _members(self, group):
        if group not in self.sets:
            raise CatalogueError('INVALID_GEO_SET')
        item = self.sets[group]
        if item['mode'] == 'reference':
            item = self.sets[item['composition']]
        if item['mode'] == 'reference':
            raise CatalogueError('INVALID_GEO_SET')
        return item

    def alternative_coverage(self, metric, geo, period_from, period_to, frequency, *, exclude_binding):
        """Host-only accepted binding coverage, including different definitions.

        Only hydrated observed cells count. A span or metadata witness cannot
        establish coverage, and this seam never selects or merges sources.
        """
        axis = periods(frequency, period_from, period_to)
        metric_id = self.cat._metric(metric)['id']
        candidates = []
        for binding in self.cat.bindings.values():
            if (binding['metric_id'] != metric_id or binding['frequency'] != frequency
                    or binding['binding_key'] == exclude_binding):
                continue
            series = [s for s in self.cat._series(binding) if s['dimensions'][binding['dimension_map']['geo']] == geo]
            if len(series) != 1:
                continue
            cells = []
            for period in axis:
                row = self.cat.observations.get((series[0]['id'], period), {})
                observed = (row.get('has_value') is True and row.get('value_num') is not None
                            and 'partial' not in row.get('cell_flags', []))
                cells.append(dict(period=period, observed=observed))
            candidates.append(dict(binding_id=binding['binding_key'], binding_version_id=binding['id'],
                publisher_id=binding['publisher_id'], publisher=binding['publisher_label'],
                comparability_class=binding['comparability_class'],
                definition=' '.join(v for v in (binding.get('population_note'), binding.get('definition_note')) if v), cells=cells))
        return sorted(candidates, key=lambda c: c['binding_id'])

    def catalogue_coverage(self, metric, geos, geo_set, period_from, period_to, frequency):
        axis = periods(frequency, period_from, period_to)
        if (geos is None) == (geo_set is None):
            raise CatalogueError('INVALID_GEOGRAPHIES', 'Supply geos or a set, exclusively')
        group = self._members(geo_set) if geo_set is not None else None
        reporting = group is not None and group['mode'] == 'reporting'
        if geos is not None:
            if (not isinstance(geos, list) or not 1 <= len(geos) <= 250
                    or any(not isinstance(g, str) for g in geos) or len(set(geos)) != len(geos)):
                raise CatalogueError('INVALID_GEOGRAPHIES')
            members = sorted({self.iso_codes.get(g, g) for g in geos})
        else:
            members = sorted(group['members'])
        if not set(members) <= self.country_codes:
            raise CatalogueError('INVALID_GEOGRAPHIES', 'Only known countries are members')
        m = self.cat._metric(metric)
        policies = [p for p in self.snapshot['policies'] if p['metric_id'] == m['id'] and p['status'] == 'accepted']
        if len(policies) != 1:
            raise CatalogueError('AMBIGUOUS_PRIMARY')
        policy = policies[0]
        rules = {r['binding_id']: r for r in self.snapshot['rules'] if r['policy_id'] == policy['id']
            and r['status'] == 'accepted' and r['use_when'] == 'always' and r['conditions'].get('frequency') == frequency}
        eligible = [b for b in self.cat.bindings.values() if b['metric_id'] == m['id']
            and b['frequency'] == frequency and b['id'] in rules
            and b['comparability_class'] == policy['scope'].get('primary_classes', {}).get(frequency)]
        # Missing native series remain visible, but a partial binding may not
        # displace one covering all requested countries with native series.
        known = set().union(*(set(self.cat._geos(b)) for b in eligible)) & set(members)
        candidates = []
        for b in eligible:
            if not reporting and not known <= set(self.cat._geos(b)):
                continue
            expected = sorted(set(self.cat._geos(b)) & self.country_codes) if reporting else members
            if len(expected) * len(axis) > 50000:
                raise CatalogueError('COVERAGE_LIMIT')
            # Reuse native coverage one country at a time: the old query's 30-geo
            # cap does not constrain a metadata lookup for a larger country set.
            coverage = {g: self.cat.coverage(b['binding_key'], [g], period_from, period_to) for g in expected}
            ids = {s['id'] for s in self.cat._series(b) if s['dimensions'][b['dimension_map']['geo']] in expected}
            span = len({o['period_key'] for o in self.snapshot['observations'] if o['series_id'] in ids})
            rank = (-sum(c['cells_observed'] for c in coverage.values()), -span,
                -int(len(expected) > 1 and b['source_key'] == 'eurostat-statistics'), rules[b['id']]['ordinal'])
            candidates.append((rank, b, expected, coverage))
        candidates.sort(key=lambda c: (c[0], c[1]['binding_key']))
        if not candidates or len(candidates) > 1 and candidates[0][0] == candidates[1][0]:
            raise CatalogueError('AMBIGUOUS_PRIMARY')
        _, binding, expected, coverage = candidates[0]
        series = self.cat._series(binding)
        countries = []
        for geo in expected:
            matches = [s for s in series if s['dimensions'][binding['dimension_map']['geo']] == geo]
            missing = {x['period']: x['missing_reason'] for x in coverage[geo]['missing']}
            cells = []
            for p in axis:
                observation = self.cat.observations.get((matches[0]['id'], p)) if matches else None
                has_value = bool(observation and observation['has_value'])
                reason = None if has_value else (observation or {}).get('missing_reason') or missing.get(p, 'not_observed')
                cells.append(dict(period=p, has_value=has_value, missing_reason=reason))
            countries.append(dict(geo=geo, binding_id=binding['binding_key'], cells=cells))
        return dict(metric=m['metric_key'], geo_set=geo_set, composition=group['composition'] if group else None,
            binding_id=binding['binding_key'], binding_version_id=binding['id'], publisher_id=binding['publisher_id'],
            frequency=frequency, period_from=period_from, period_to=period_to,
            members=[g for g in expected if not reporting or coverage[g]['cells_observed'] > 0],
            cells_observed=sum(c['cells_observed'] for c in coverage.values()), countries=countries)
