"""Compile intent against a frozen catalogue. No word meaning is decided here."""
from copy import deepcopy
from dataclasses import dataclass, asdict, replace
from hashlib import sha256
import json

from jsonschema import ValidationError
from railway_engine.calculations.contracts import validator
from railway_engine.catalogue import Catalogue, CatalogueError
from railway_engine.catalogue.service import periods, normalize
from .catalogue import ReferenceData

def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str).encode()).hexdigest()

def apply_patch(value, patch):
    """Merge typed Ask fields; null explicitly clears a nullable contract field."""
    result = deepcopy(value)
    for key, item in patch.items():
        if isinstance(item, dict) and isinstance(result.get(key), dict): result[key] = apply_patch(result[key], item)
        else: result[key] = deepcopy(item)
    return result

class CompileError(ValueError):
    def __init__(self, code, violations=()):
        self.code, self.violations = code, list(violations)
        super().__init__(code)

@dataclass(frozen=True)
class Pipeline:
    ask_json: str
    snapshot_sha256: str
    rules_sha256: str
    sources: tuple
    geos: tuple
    reference_geos: tuple
    highlight: tuple
    period_from: str
    period_to: str
    frequency: str
    steps: tuple
    step_types: tuple
    outputs: tuple
    expected_cells: tuple
    coverage: dict
    set_proof: dict | None
    corrections: tuple
    assumptions: tuple
    not_applied: tuple
    understood_as: str
    violations: tuple = ()

    @property
    def ask(self): return json.loads(self.ask_json)

    @property
    def sha256(self):
        data = asdict(self); data.pop('violations')
        # Future navigation choices do not change this execution's identity.
        for correction in data['corrections']: correction.pop('undo', None)
        for assumption in data['assumptions']: assumption.pop('alternative', None)
        return digest(data)

    def to_dict(self): return asdict(self) | {'schema':'pipeline/1', 'pipeline_sha256':self.sha256}

def entities(ask):
    for key in ('measures','geos','highlight','references'):
        for i, item in enumerate(ask.get(key, [])):
            yield f'/{key}/{i}', item.get('metric', item.get('id')), item['from'], key
    for key in ('geo_set','publisher'):
        if ask.get(key): yield '/'+key, ask[key]['id'], ask[key]['from'], key
    for key in ('period','frequency'):
        yield '/'+key, ask[key].get('value', ask[key].get('anchor')), ask[key]['origin'], key

def _types(steps, axis, source_count):
    kind, result = 'series', []
    for i, step in enumerate(steps):
        op = step['op']
        if op == 'select_point':
            if kind != 'series' or step['period'] not in axis: raise CompileError('STEP_TYPE: select_point needs a held series period')
            kind = 'cross_section'
        elif op in ('change.pct','change.diff','summary'):
            if kind != 'series' or step['from'] not in axis or step['to'] not in axis or step['from'] >= step['to']:
                raise CompileError('STEP_TYPE: change needs two ordered periods in a series')
            kind = 'table' if op == 'summary' else 'cross_section'
        elif op == 'rescale.index_base':
            if kind != 'series' or step['base_period'] not in axis: raise CompileError('STEP_TYPE: index needs a series base')
        elif op == 'append':
            if kind != 'series' or step['source'] >= source_count: raise CompileError('STEP_TYPE: append needs another compatible source')
        elif op == 'rank':
            if kind != 'cross_section': raise CompileError('STEP_TYPE: rank needs a cross-section')
            kind = 'table'
        elif op == 'top_n':
            if kind != 'table' or not any(s['op'] == 'rank' for s in steps[:i]): raise CompileError('STEP_TYPE: top_n needs a ranked table')
        else: raise CompileError('STEP_TYPE: unregistered operation')
        result.append(kind)
    return tuple(result)


def _source_chain(steps, sources, cat):
    """Reject unused operands and incompatible appends before numerical work."""
    if len(sources) > 1 and steps and steps[0]['op'] != 'append':
        raise CompileError('MULTI_MEASURE_REQUIRES_APPEND')
    left = sources[0]
    for step in steps:
        if step['op'] != 'append': continue
        right = sources[step['source']]
        identities = ('metric_version_id', 'publisher_id', 'comparability_class', 'frequency')
        if any(left[key] != right[key] for key in identities):
            raise CompileError('APPEND_DEFINITION_DIFFERS')
        semantics = [cat.semantics[cat._binding(source['binding_id'])['semantics_id']] for source in (left, right)]
        units = ('unit_code', 'unit_dimension', 'scale_to_base')
        if any(semantics[0].get(key) != semantics[1].get(key) for key in units):
            raise CompileError('APPEND_UNITS_DIFFER')
        definitions = ('measure_kind', 'time_rollup', 'geo_rollup', 'additive_axes')
        if any(semantics[0].get(key) != semantics[1].get(key) for key in definitions):
            raise CompileError('APPEND_DEFINITION_DIFFERS')
        if set(left['geos']) & set(right['geos']) and max(left['period_from'], right['period_from']) <= min(left['period_to'], right['period_to']):
            raise CompileError('APPEND_OVERLAP')


def _operation_text(step):
    op = step['op']
    if op == 'select_point': return 'select '+step['period']
    if op == 'rank': return 'rank '+('ascending' if step['order'] == 'asc' else 'descending')
    if op == 'top_n': return 'top '+str(step['n'])
    if op == 'rescale.index_base': return 'index to base '+step['base_period']
    if op == 'append': return 'append source '+str(step['source']+1)
    label = {'change.pct':'percent change', 'change.diff':'difference', 'summary':'change summary'}[op]
    return label+' from '+step['from']+' to '+step['to']

def compile_ask(ask, snapshot, *, question=None, reference=None, trusted_context=None,
                auto_repair=False, _options=True):
    from railway_engine.rules.types import RuleContext, FieldIssue, EntityCollision, PeriodCoverage, MissingCell
    from railway_engine.rules import evaluate, load_registry
    a = deepcopy(ask)
    try: validator('schema/ask.schema.json').validate(a)
    except ValidationError as exc: raise CompileError('ASK_SCHEMA: '+exc.message) from exc
    period = a['period']
    explicit = (period.get('from') is not None, period.get('to') is not None)
    if explicit[0] != explicit[1] or (all(explicit) and period.get('anchor')) or (not any(explicit) and not period.get('anchor')):
        raise CompileError('ASK_SCHEMA: provide both period bounds or one period anchor')
    if not a['geos'] and not a['geo_set']:
        raise CompileError('NO_COUNTRIES')
    cat = Catalogue(deepcopy(snapshot.snapshot if isinstance(snapshot, Catalogue) else snapshot))
    reference = reference or ReferenceData()
    trusted_context = trusted_context or {}
    registry = load_registry()
    invalid_ids, invalid_origins, collisions, corrections = [], [], [], []
    held_geos = {g for b in cat.bindings.values() for g in cat._geos(b)}
    for path, ident, origin, kind in entities(a):
        known = (ident in cat.metrics if kind == 'measures' else ident in held_geos if kind in ('geos','highlight','references')
                 else any(b['publisher_id'] == ident for b in cat.bindings.values()) if kind == 'publisher' else True)
        if kind == 'geo_set' and ident != 'all_reporting':
            try: reference.members(ident, a['period'].get('to') or '9999')
            except ValueError: known = False
        if not known: invalid_ids.append(FieldIssue(path, 'ID is not held: '+str(ident)))
        origin_kind, evidence = next(iter(origin.items()))
        valid = ((question is not None and evidence in question) if origin_kind == 'heard' else
                 ident in trusted_context.get(evidence, ()) if origin_kind in ('context','set') else
                 (kind == 'frequency' and ident == 'A' and evidence == 'frequency.annual') or
                 (kind == 'period' and ident in ('latest','full_range') and evidence == 'period.'+str(ident)))
        if not valid: invalid_origins.append(FieldIssue(path, 'Origin is not proved by the trusted input.'))
        if origin_kind != 'heard' or kind not in ('geos','highlight','references','measures'): continue
        if kind != 'measures':
            if not isinstance(reference.territories, dict):
                raise CompileError('TERRITORY_REFERENCE_INVALID')
            if not reference.territories.get('territories'):
                raise CompileError('TERRITORY_REFERENCE_UNAVAILABLE')
            try:
                exact = reference.exact_territories(evidence)
            except (TypeError, KeyError, AttributeError) as exc:
                raise CompileError('TERRITORY_REFERENCE_INVALID') from exc
            for territory in exact:
                territory_id = territory.get('catalogue_code') or territory['code']
                if territory_id not in held_geos and territory_id != ident:
                    names = territory['names'].get('en', territory['code'])
                    collisions.append(EntityCollision(path, ident, territory_id, names[0] if isinstance(names, list) else names))
        terms = {normalize(t['term']) for t in cat.terms if t['target_key'] == ident} | {normalize(str(ident))}
        if kind != 'measures':
            records = [*reference.geographies, *reference.territories['territories']]
            for geography in records:
                if (geography.get('catalogue_code') or geography['code']) != ident: continue
                terms.add(normalize(geography['code']))
                for names in [*geography['names'].values(), *geography.get('aliases', {}).values()]:
                    terms.update(normalize(name) for name in (names if isinstance(names, list) else [names]))
        if normalize(evidence) not in terms:
            label = cat.metrics[ident]['label'] if kind == 'measures' and known else reference.label(ident)
            undo = {'geos':[g for g in a['geos'] if g['id'] != ident]} if kind == 'geos' else None
            corrections.append(dict(heard=evidence, id=ident, label=label, text=f"Read '{evidence}' as {label}.", undo=undo))
    ctx = RuleContext(invalid_ids=tuple(invalid_ids), invalid_origins=tuple(invalid_origins), collisions=tuple(collisions),
                      geos=tuple(g['id'] for g in a['geos']), step_count=len(a['steps']))
    violations = evaluate(ctx, registry=registry)
    sources, expected, missing, period_facts = [], [], [], []
    geos = tuple(g['id'] for g in a['geos'])
    refs = tuple(g['id'] for g in a.get('references', []))
    first, last = a['period'].get('from'), a['period'].get('to')
    freq = a['frequency']['value']
    set_proof = None
    assumptions = deepcopy(a.get('assumptions', []))
    if a['frequency']['origin'].get('default') == 'frequency.annual':
        assumptions.append(dict(code='FREQUENCY_ANNUAL', text='Using annual frequency.', material=True, alternative=None))
    observed = 0
    if not any(v.severity == 'block' for v in violations):
        try:
            for measure in a['measures']:
                metric = cat._metric(measure['metric'])
                bindings = [b for b in cat.bindings.values() if b['metric_id'] == metric['id'] and b['frequency'] == freq
                            and (a['publisher'] is None or b['publisher_id'] == a['publisher']['id'])]
                if not bindings: raise CompileError('BINDING_UNAVAILABLE')
                held = sorted({o['period_key'] for b in bindings for s in cat._series(b) for o in cat.snapshot['observations']
                               if o['series_id'] == s['id']})
                if not held: raise CompileError('NO_EVIDENCE')
                if not first or not last:
                    anchor = a['period'].get('anchor')
                    if anchor not in ('latest','full_range'): raise CompileError('PERIOD_ANCHOR_REQUIRED')
                    first, last = (held[-1], held[-1]) if anchor == 'latest' else (held[0], held[-1])
                    assumptions.append(dict(code='PERIOD_'+anchor.upper(), text=f'Using {first} to {last}.', material=True, alternative=None))
                axis = periods(freq, first, last)
                candidates = geos
                excluded_before_binding = set()
                if a['geo_set']:
                    members = tuple(sorted({g for b in bindings for g in cat._geos(b) if not reference.is_aggregate(g)})) if a['geo_set']['id'] == 'all_reporting' else reference.members(a['geo_set']['id'], last)
                    candidates = tuple(dict.fromkeys((*geos, *members)))
                    if a['geo_set']['id'] != 'all_reporting':
                        known_territories = {g.get('catalogue_code') or g['code'] for g in reference.territories.get('territories', [])}
                        binding_geos = {g for b in bindings for g in cat._geos(b)}
                        explicit_geos = {g['id'] for g in a['geos']}
                        excluded_before_binding = (set(members) & known_territories) - binding_geos - explicit_geos
                        candidates = tuple(g for g in candidates if g not in excluded_before_binding)
                if not candidates: raise CompileError('NO_COUNTRIES')
                if a['geo_set'] and a['geo_set']['id'] == 'all_reporting':
                    explicit_geos = {g['id'] for g in a['geos']}
                    reporting = set()
                    for candidate_binding in bindings:
                        series_geos = {s['id']:s['dimensions'][candidate_binding['dimension_map']['geo']] for s in cat._series(candidate_binding)}
                        reporting.update(series_geos[o['series_id']] for o in cat.snapshot['observations']
                                         if o['series_id'] in series_geos and o['has_value'] and o['period_key'] in axis)
                    available_candidates = tuple(g for g in candidates if g in reporting or g in explicit_geos)
                    if available_candidates:
                        excluded_before_binding = set(candidates)-set(available_candidates)
                        candidates = available_candidates
                expanded = replace(ctx, geos=candidates, cell_count=len(candidates) * len(axis) * len(a['measures']),
                    invalid_ids=ctx.invalid_ids+tuple(FieldIssue('/geo_set', 'ID is not held: '+g) for g in candidates if g not in held_geos))
                if any(v.severity == 'block' for v in evaluate(expanded, registry=registry)):
                    ctx, geos = expanded, candidates
                    break
                named = bindings[0]['binding_key'] if a['publisher'] and len(bindings) == 1 else None
                chosen = cat.select_binding(measure['metric'], list(candidates), freq, first, last, binding_id=named)
                binding = cat._binding(chosen['binding_id'])
                if chosen['conversion_scale'] != '1' or chosen['conversion_offset'] != '0': raise CompileError('CONVERSION_UNAVAILABLE')
                for geo in refs:
                    matches = [s for s in cat._series(binding) if s['dimensions'][binding['dimension_map']['geo']] == geo]
                    if len(matches) != 1: raise CompileError('REFERENCE_BINDING_UNAVAILABLE')
                if a['geo_set']:
                    explicit_geos = {g['id'] for g in a['geos']}
                    included = tuple(g for g in candidates if g in explicit_geos or chosen['coverage']['by_geo'][g]['cells_observed'] > 0) if a['geo_set']['id'] == 'all_reporting' else candidates
                    excluded = sorted(excluded_before_binding | (set(candidates)-set(included)))
                    if set_proof is not None and geos != included: raise CompileError('SET_DIFFERS_BETWEEN_MEASURES')
                    geos = included
                    if not geos:
                        # Keep a typed provisional set for the period repair, never execute it.
                        geos = candidates
                    set_proof = dict(id=a['geo_set']['id'], members=list(geos), excluded=excluded,
                                     snapshot_sha256=digest(cat.snapshot), period_from=first, period_to=last,
                                     binding_version_id=binding['id'])
                    assumptions.append(dict(code='GEO_SET_ALL_REPORTING' if a['geo_set']['id'] == 'all_reporting' else 'GEO_SET',
                        text=f"{a['geo_set']['id']} = {len(geos)} countries for {first} to {last}; excluded: {', '.join(excluded) or 'none'}.", material=True, alternative=None))
                if not geos: raise CompileError('NO_COUNTRIES')
                coverage = cat.coverage(chosen['binding_id'], list(geos), first, last)
                observed += coverage['cells_observed']
                sid = f's{len(sources)+1}'
                expected.extend((sid,g,p) for g in geos for p in axis)
                missing.extend(MissingCell('/sources/'+sid, m['geo'], m['period'], m['missing_reason']) for m in coverage['missing'])
                bound_held = sorted({o['period_key'] for s in cat._series(binding) for o in cat.snapshot['observations'] if o['series_id'] == s['id']})
                period_facts.append(PeriodCoverage('/period', tuple(axis), tuple(periods(freq,bound_held[0],bound_held[-1]))))
                sources.append(dict(id=sid, metric_id=measure['metric'], metric_version_id=metric['id'],
                    binding_id=binding['binding_key'], binding_version_id=binding['id'], publisher_id=binding['publisher_id'],
                    comparability_class=binding['comparability_class'], unit_code=chosen['unit'], frequency=freq,
                    geos=list(geos), period_from=first, period_to=last))
            if len(geos) != len(set(geos)): raise CompileError('DUPLICATE_COUNTRIES')
            ctx = replace(ctx, geos=geos, periods=tuple(period_facts), missing_cells=tuple(missing),
                          aggregate_geos=tuple(g for g in geos if reference.is_aggregate(g)),
                          compares_countries=any(s['op'] in ('rank','summary') for s in a['steps']), cell_count=max(ctx.cell_count, len(expected)))
            violations = evaluate(ctx, registry=registry)
        except CatalogueError as exc: raise CompileError(exc.code) from exc
    wire = [v.to_dict() | {'fix_options': []} for v in violations]
    if _options:
        for value in wire:
            seen = set()
            for repair in value['repairs']:
                for label, patch in _repairs(repair['generator'], value, a, cat, reference, sources):
                    patch_id = digest(patch)[:16]
                    if patch_id in seen: continue
                    repaired = apply_patch(a, patch)
                    try:
                        compiled = compile_ask(repaired, cat, question=question, reference=reference,
                            trusted_context=trusted_context, _options=False)
                    except (CompileError, ValueError): continue
                    if compiled.coverage['observed'] == 0: continue
                    seen.add(patch_id)
                    value['fix_options'].append(dict(id=patch_id, label=label, patch=patch, safe=repair['safe'],
                                                    generator=repair['generator'], pipeline_sha256=compiled.sha256))
    blocked = [v for v in wire if v['severity'] == 'block']
    if blocked:
        if auto_repair:
            fix = next((f for v in blocked for f in v['fix_options'] if f['safe']), None)
            if fix:
                repaired = apply_patch(a, fix['patch'])
                repaired.setdefault('assumptions', []).append(dict(code='PERIOD_CLAMPED_TO_HELD' if fix['generator'] == 'clamp_period' else 'AGGREGATES_AS_REFERENCE',
                    text=fix['label'], material=True, alternative=None))
                return compile_ask(repaired, cat, question=question, reference=reference, trusted_context=trusted_context)
        raise CompileError(', '.join(v['rule'] for v in blocked), wire)
    axis = periods(freq, first, last)
    types = _types(a['steps'], axis, len(sources))
    _source_chain(a['steps'], sources, cat)
    for output in a['outputs']:
        if output['show'] == 'step' and output['step'] >= len(types): raise CompileError('OUTPUT_STEP_UNAVAILABLE')
    if any(g['id'] not in geos for g in a['highlight']): raise CompileError('HIGHLIGHT_OUTSIDE_SCOPE')
    if _options:
        for item, key in [(c, 'undo') for c in corrections] + [(s, 'alternative') for s in assumptions]:
            patch = item.get(key)
            if patch is None: continue
            try:
                candidate = compile_ask(apply_patch(a, patch), cat, question=question, reference=reference,
                                        trusted_context=trusted_context, _options=False)
                if candidate.coverage['observed'] == 0: item[key] = None
            except CompileError:
                item[key] = None
    reading = [', '.join(cat.metrics[m['metric']]['label'] for m in a['measures']),
               ', '.join(reference.label(g) for g in geos), f'{first} to {last}',
               'yearly' if freq == 'A' else 'quarterly']
    if a['steps']: reading.append(' then '.join(_operation_text(step) for step in a['steps']))
    if a['highlight']: reading.append('highlight '+', '.join(reference.label(g['id']) for g in a['highlight']))
    if refs: reading.append('reference lines '+', '.join(reference.label(g) for g in refs))
    understood = 'Understood as: '+'; '.join(reading)+'.'
    return Pipeline(json.dumps(a,sort_keys=True), digest(cat.snapshot), registry.digest, tuple(sources), geos, refs,
        tuple(g['id'] for g in a['highlight']), first, last, freq, tuple(a['steps']), types, tuple(a['outputs']), tuple(expected),
        dict(expected=len(expected), observed=observed, missing=[asdict(m) for m in missing]), set_proof, tuple(corrections),
        tuple(assumptions), tuple(a['not_applied']), understood, tuple(wire))

def _repairs(generator, violation, a, cat, reference, sources):
    """Generate patches only for names declared by the validated rule pack."""
    if generator == 'choose_catalogue_id':
        for i, m in enumerate(a['measures']):
            if m['metric'] not in cat.metrics:
                for metric in sorted(cat.metrics):
                    ms = deepcopy(a['measures']); ms[i]['metric'] = metric
                    yield 'Use '+cat.metrics[metric]['label'], {'measures':ms}
        held = {g for b in cat.bindings.values() for g in cat._geos(b)}
        keep = [g for g in a['geos'] if g['id'] in held]
        if keep and keep != a['geos']:
            omitted = [{'text':g['from'].get('heard', g['id']), 'why':'territory_not_held'} for g in a['geos'] if g not in keep]
            yield 'Drop unavailable countries', {'geos':keep, 'not_applied':a['not_applied']+omitted}
    if generator in ('cite_or_drop_entity','drop_not_held'):
        for i, geo in enumerate(a['geos']):
            if violation['path'] != '/geos/'+str(i): continue
            remaining = a['geos'][:i]+a['geos'][i+1:]
            if remaining or a['geo_set']:
                yield 'Drop '+geo['id']+' and state it is not applied', {'geos':remaining,
                    'not_applied':a['not_applied']+[{'text':geo['from'].get('heard',geo['id']),'why':'territory_not_held' if generator=='drop_not_held' else 'not_understood'}]}
    if generator == 'move_aggregates_to_reference':
        aggregates = [g for g in a['geos'] if reference.is_aggregate(g['id'])]
        yield 'Show publisher aggregates separately as reference lines', {'geos':[g for g in a['geos'] if g not in aggregates],
            'references':a.get('references',[])+aggregates}
    if generator in ('common_period','clamp_period') and sources:
        axes = []
        for source in sources:
            b = cat._binding(source['binding_id'])
            for g in source['geos']:
                ids = {s['id'] for s in cat._series(b) if s['dimensions'][b['dimension_map']['geo']] == g}
                axes.append({o['period_key'] for o in cat.snapshot['observations'] if o['series_id'] in ids and o['has_value']})
        common = sorted(set.intersection(*axes)) if axes else []
        within = [p for p in common if (a['period'].get('from') or p) <= p <= (a['period'].get('to') or p)]
        use = within or common
        if use:
            first, last = use[0], use[-1]
            steps = deepcopy(a['steps'])
            for step in steps:
                if 'from' in step: step.update({'from':first,'to':last})
                if 'period' in step: step['period'] = last
                if 'base_period' in step: step['base_period'] = first
            yield f'Use common published period {first} to {last}', {'period':{'from':first,'to':last},'steps':steps}
    if generator == 'drop_missing_geos':
        missing_geos = {cell['geo'] for source in sources for cell in cat.coverage(source['binding_id'], source['geos'], source['period_from'], source['period_to'])['missing']}
        remaining = [geo for geo in a['geos'] if geo['id'] not in missing_geos]
        if remaining and remaining != a['geos']:
            yield 'Keep countries with complete requested coverage', {'geos':remaining, 'geo_set':None,
                'not_applied':a['not_applied']+[{'text':geo['id'],'why':'not_understood'} for geo in a['geos'] if geo['id'] in missing_geos]}
    if generator == 'top_n':
        # Explicitly state the narrowed scope; never silently truncate alphabetically.
        candidates = list({geo['id']:geo for geo in [*a['geos'], *a['highlight']]}.values())
        for geo in candidates[:4]:
            yield 'Show '+reference.label(geo['id'])+' only', {'geos':[geo], 'geo_set':None, 'highlight':[], 'steps':[], 'outputs':[{'show':'series'}],
                'assumptions':a.get('assumptions',[])+[dict(code='NARROWED_SCOPE', text='Show '+reference.label(geo['id'])+' only; requested steps are not applied.', material=True, alternative=None)]}
    if generator == 'named_set' and a['geo_set']:
        groups = reference.sets.get('groups', reference.sets.get('sets', []))
        identifiers = sorted(groups) if isinstance(groups, dict) else sorted(g.get('id', g.get('key')) for g in groups)
        for ident in identifiers:
            if ident != a['geo_set']['id']:
                yield 'Use country set '+ident, {'geo_set':dict(a['geo_set'], id=ident),
                    'assumptions':a.get('assumptions',[])+[dict(code='NARROWED_SET', text='Using country set '+ident+'.', material=True, alternative=None)]}
