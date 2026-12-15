"""Compile intent against a frozen catalogue. No word meaning is decided here."""
from copy import deepcopy
from dataclasses import dataclass, asdict, field, replace
from hashlib import sha256
import json

from jsonschema import ValidationError
from railway_engine.calculations.contracts import validator
from railway_engine.catalogue import Catalogue, CatalogueError
from railway_engine.catalogue.service import periods, normalize
from .catalogue import ReferenceData
from railway_engine.rules.types import EXECUTABLE_OPERATIONS, SkillPolicy
from railway_engine.rules.facts import (
    usable_outputs, cell,
    denominator_needs, output_periods, published_periods,
)
from railway_engine.calculations.arithmetic import OPERATIONS as ARITHMETIC_OPERATIONS
from railway_engine.calculations.operation_shapes import calculations_sha256
from .arithmetic import operation_facts, compile_shapes, origin_issues, membership_data, frequency_issues, comparison_geos

def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, default=str).encode()).hexdigest()

def apply_patch(value, patch):
    """ask-field-merge/1: objects merge, arrays replace, literal null clears."""
    result = deepcopy(value)
    for key, item in patch.items():
        if isinstance(item, dict) and isinstance(result.get(key), dict): result[key] = apply_patch(result[key], item)
        else: result[key] = deepcopy(item)
    return result

class CompileError(ValueError):
    def __init__(self, code, violations=()):
        self.code, self.violations = code, list(violations)
        super().__init__(code)


class InvalidProposal(CompileError):
    """An invalid typed Ask, repairable without querying candidate evidence."""


def validate_proposal(ask):
    """Check structure and SQL period domains before any candidate reads.

    Coverage, entity identity, frequency compatibility and other semantic rules
    still need the hydrated catalogue and remain in the full compiler.
    """
    try:
        validator('schema/ask.schema.json').validate(ask)
    except ValidationError as exc:
        # Preserve the compiler's policy diagnostics for unknown operations.
        # All remaining fields, including malformed known operations, are typed.
        raw_steps = ask.get('steps') if isinstance(ask, dict) else None
        if not isinstance(raw_steps, list):
            raise InvalidProposal('ASK_SCHEMA: '+exc.message) from exc
        unknown = [i for i, step in enumerate(raw_steps[:6]) if isinstance(step, dict)
                   and isinstance(step.get('op'), str)
                   and step['op'] not in (*EXECUTABLE_OPERATIONS, *ARITHMETIC_OPERATIONS)]
        if not unknown:
            raise InvalidProposal('ASK_SCHEMA: '+exc.message) from exc
        probe = deepcopy(ask)
        for i in unknown:
            probe['steps'][i] = {'op':'select_point', 'period':'2010'}
        try:
            validator('schema/ask.schema.json').validate(probe)
        except ValidationError as other:
            raise InvalidProposal('ASK_SCHEMA: '+other.message) from other
    scopes = [('/period', ask['period'])]
    scopes.extend((f'/measures/{i}/scope/period', measure['scope']['period'])
                  for i, measure in enumerate(ask['measures']) if measure.get('scope'))
    for path, period in scopes:
        first, last = period.get('from'), period.get('to')
        explicit = (first is not None, last is not None)
        if (explicit[0] != explicit[1] or (all(explicit) and period.get('anchor'))
                or (not any(explicit) and not period.get('anchor'))):
            raise InvalidProposal('ASK_SCHEMA: '+path+' needs both period bounds or one period anchor')
        if not all(explicit):
            continue
        for key, value in (('from', first), ('to', last)):
            try:
                # SQL accepts either native period domain here. Requested
                # frequency mismatches retain the compiler's P-FREQ-1 repairs.
                periods('A' if len(value) == 4 else 'Q', value, value)
            except CatalogueError as exc:
                raise InvalidProposal('ASK_SCHEMA: '+path+'/'+key+' '+exc.code) from exc
        if first > last:
            raise InvalidProposal('ASK_SCHEMA: '+path+' bounds are reversed')


@dataclass(frozen=True)
class Pipeline:
    ask_json: str
    snapshot_sha256: str
    rules_sha256: str
    skill_sha256: str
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
    step_shapes: tuple = ()
    calculations_sha256: str = ''
    arithmetic_memberships: tuple = ()

    @property
    def ask(self): return json.loads(self.ask_json)

    @property
    def sha256(self):
        data = asdict(self); data.pop('violations')
        # Future navigation choices do not change this execution's identity.
        for correction in data['corrections']:
            for key in ('undo', 'validation', 'recovery_options'): correction.pop(key, None)
        for assumption in data['assumptions']: assumption.pop('alternative', None)
        return digest(data)

    def to_dict(self): return asdict(self) | {'schema':'pipeline/1', 'pipeline_sha256':self.sha256}

def entities(ask):
    for key in ('measures','geos','highlight','references'):
        for i, item in enumerate(ask.get(key, [])):
            yield f'/{key}/{i}', item.get('metric', item.get('id')), item['from'], key
            if key == 'measures' and item.get('scope'):
                for name in ('frequency','period'):
                    value=item['scope'][name]
                    yield f'/measures/{i}/scope/{name}', value.get('value',value.get('anchor')), value['origin'], name
    for key in ('geo_set','publisher'):
        if ask.get(key): yield '/'+key, ask[key]['id'], ask[key]['from'], key
    for key in ('period','frequency'):
        yield '/'+key, ask[key].get('value', ask[key].get('anchor')), ask[key]['origin'], key
    if ask.get('normalization'):
        value = ask['normalization']
        yield '/normalization', value['kind'], value['origin'], 'normalization'
        if value['denominator']:
            yield '/normalization/denominator', value['denominator']['metric'], value['denominator']['from'], 'measures'

def _source_chain(steps, sources, cat):
    """Reject unused operands and incompatible appends before numerical work."""
    used = {0} | {s['source'] for s in steps if s['op'] == 'append'}
    if len(sources) > 1 and steps and used != set(range(len(sources))):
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
    if op in ARITHMETIC_OPERATIONS:
        return op.replace('_', ' ') + (' '+step['fn'] if 'fn' in step else '')
    if op == 'select_point': return 'select '+step['period']
    if op == 'rank': return 'rank '+('ascending' if step['order'] == 'asc' else 'descending')
    if op == 'top_n': return 'top '+str(step['n'])
    if op == 'rescale.index_base': return 'index to base '+step['base_period']
    if op == 'append': return 'append source '+str(step['source']+1)
    label = {'change.pct':'percent change', 'change.diff':'difference', 'summary':'change summary'}[op]
    return label+' from '+step['from']+' to '+step['to']

@dataclass
class _Compilation:
    cat: Catalogue
    reference: ReferenceData
    registry: object
    skill: SkillPolicy
    question: str | None
    trusted_context: dict
    candidates: int = 0
    proposals: int = 0
    alternatives: dict = field(default_factory=dict)
    checked: dict = field(default_factory=dict)

    def candidate(self, ask):
        from railway_engine.ask.execute import _native
        from railway_engine.calculations import CalculationError
        from railway_engine.calculations.core import _check_source
        key = digest(ask)
        if key in self.checked: return self.checked[key]
        if self.candidates >= 32:
            return None
        self.candidates += 1
        try:
            plan = _compile_ask(ask, self, _options=False)
            for source in plan.sources:
                _check_source(_native(plan, self.cat.snapshot, source))
                if plan.reference_geos: _check_source(_native(plan, self.cat.snapshot, source, references=True))
            result = plan if usable_outputs(plan, self.cat) else None
        except (CompileError, CatalogueError, CalculationError, ValueError):
            result = None
        self.checked[key] = result
        return result


def compile_ask(ask, snapshot, *, question=None, reference=None, trusted_context=None,
                skill: SkillPolicy | None = None, auto_repair=False, _options=True):
    """Freeze policy and inputs once, including all recursive repair compiles."""
    from railway_engine.rules import load_registry
    registry = load_registry()
    policy = skill or SkillPolicy('statistics', 'executable/1', EXECUTABLE_OPERATIONS, ('plan',),
                                 digest(dict(operations=EXECUTABLE_OPERATIONS, rule_packs=['plan'])))
    if (not isinstance(policy, SkillPolicy) or not isinstance(ask, dict) or policy.skill_id != ask.get('skill')
            or not policy.version or len(policy.sha256) != 64 or any(c not in '0123456789abcdef' for c in policy.sha256)
            or not isinstance(policy.operations, tuple) or len(set(policy.operations)) != len(policy.operations)
            or not set(policy.operations) <= set((*EXECUTABLE_OPERATIONS, *ARITHMETIC_OPERATIONS))
            or not isinstance(policy.rule_packs, tuple) or 'plan' not in policy.rule_packs
            or not set(policy.rule_packs) <= set(registry.packs)):
        raise CompileError('SKILL_POLICY_INVALID')
    frozen = deepcopy(snapshot.snapshot if isinstance(snapshot, Catalogue) else snapshot)
    if frozen.get('coverage_complete', True) is not True:
        raise CompileError('COVERAGE_INCOMPLETE')
    keys = [(o['series_id'], o['period_key']) for o in frozen['observations']]
    if len(keys) != len(set(keys)): raise CompileError('DUPLICATE_OBSERVATIONS')
    try: cat = Catalogue(frozen)
    except CatalogueError as exc: raise CompileError(exc.code) from exc
    session = _Compilation(cat, deepcopy(reference or ReferenceData()), registry, policy, question,
                           deepcopy(trusted_context or {}), alternatives={})
    return _compile_ask(ask, session, auto_repair=auto_repair, _options=_options)


def _compile_ask(ask, session, *, auto_repair=False, _options=True):
    from railway_engine.rules.types import RuleContext, FieldIssue, EntityCollision, PeriodCoverage, MissingCell
    from railway_engine.rules import evaluate
    cat, reference, registry = session.cat, session.reference, session.registry
    question, trusted_context = session.question, session.trusted_context
    a = deepcopy(ask)
    validate_proposal(a)
    a = reference.native_aggregate_scope(a)
    if not a['geos'] and not a['geo_set']:
        raise CompileError('NO_COUNTRIES')
    if len(a['geos']) != len({g['id'] for g in a['geos']}): raise CompileError('DUPLICATE_COUNTRIES')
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
        context_ids = trusted_context.get(evidence, ())
        period_proved = False
        if kind == 'period' and ident is None and origin_kind == 'context':
            scope = a
            for part in path.strip('/').split('/'):
                scope = scope[int(part)] if isinstance(scope, list) else scope[part]
            # Explicit catalogue intervals have a string identity. Preserve the
            # existing anchor/recipe origins while binding saved gap replays to
            # both endpoints; saved contexts themselves only permit strings.
            period_proved = bool(scope.get('from') and scope.get('to')
                                 and scope['from']+'/'+scope['to'] in context_ids)
        valid = ((question is not None and evidence in question) if origin_kind == 'heard' else
                 ident in context_ids or period_proved if origin_kind in ('context','set') else
                 (kind == 'frequency' and ident == 'A' and evidence == 'frequency.annual') or
                 (kind == 'period' and ident in ('latest','full_range') and evidence == 'period.'+str(ident)) or
                 (origin_kind == 'default' and kind == 'geos' and evidence == 'repair.P-GEO-1'
                  and _aggregate_origin(a, cat, reference, ident)))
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
            if path.startswith('/normalization/denominator'):
                undo = {'normalization': None}
            elif kind == 'measures':
                undo = {'measures': [m for m in a['measures'] if m['metric'] != ident]}
            else:
                undo = {kind: [g for g in a.get(kind, []) if g['id'] != ident]}
            corrections.append(dict(heard=evidence, id=ident, label=label, text=f"Read '{evidence}' as {label}.", undo=undo))
    issues = frequency_issues(a)
    invalid_origins.extend(origin_issues(a, question, trusted_context))
    ctx = RuleContext(invalid_ids=tuple(invalid_ids), invalid_origins=tuple(invalid_origins), collisions=tuple(collisions),
                      geos=tuple(g['id'] for g in a['geos']), step_count=len(a['steps']),
                      frequency_issues=tuple(i for i in issues if i.path.startswith('/period')),
                      allowed_operations=session.skill.operations)
    violations = evaluate(ctx, registry=registry)
    sources, expected, missing, period_facts, outputs = [], [], [], [], []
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
            root_first, root_last, root_freq = first, last, freq
            for measure in a['measures']:
                scoped = a | (measure.get('scope') or {})
                freq = scoped['frequency']['value']
                first, last = scoped['period'].get('from'), scoped['period'].get('to')
                source_explicit = bool(first)
                if measure.get('scope') is None and scoped['period'].get('anchor') != 'full_range':
                    first, last = root_first, root_last
                metric = cat._metric(measure['metric'])
                bindings = [b for b in cat.bindings.values() if b['metric_id'] == metric['id'] and b['frequency'] == freq
                            and (a['publisher'] is None or b['publisher_id'] == a['publisher']['id'])]
                if not bindings:
                    if any(b['metric_id'] == metric['id'] and b['frequency'] != freq for b in cat.bindings.values()):
                        issues += (FieldIssue('/frequency', 'No held binding supports the requested frequency.'),)
                        break
                    raise CompileError('BINDING_UNAVAILABLE')
                historical_candidates = geos
                if a['geo_set']:
                    members = (tuple(sorted({g for b in bindings for g in cat._geos(b) if not reference.is_aggregate(g)}))
                               if a['geo_set']['id'] == 'all_reporting' else reference.members(a['geo_set']['id'], last or '9999'))
                    historical_candidates = tuple(dict.fromkeys((*geos, *members)))
                held = sorted({p for b in bindings for p in published_periods(cat, b, historical_candidates)})
                if not held:
                    if any(b['metric_id'] == metric['id'] and b['frequency'] != freq and cat._series(b) for b in cat.bindings.values()):
                        issues += (FieldIssue('/frequency', 'No cells are held at the requested frequency.'),)
                        break
                    raise CompileError('NO_EVIDENCE')
                if not first or not last:
                    anchor = scoped['period'].get('anchor')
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
                # The implicit anchor belongs to the chosen publisher. A
                # longer secondary publication cannot widen its native range.
                if not source_explicit and (measure.get('scope') is not None or not sources
                                            or scoped['period'].get('anchor') == 'full_range'):
                    bound_held = published_periods(cat, binding, historical_candidates)
                    if not bound_held:
                        raise CompileError('NO_EVIDENCE')
                    first, last = ((bound_held[-1], bound_held[-1]) if scoped['period']['anchor'] == 'latest'
                                   else (bound_held[0], bound_held[-1]))
                    axis = periods(freq, first, last)
                    for assumption in reversed(assumptions):
                        if assumption['code'] == 'PERIOD_'+scoped['period']['anchor'].upper():
                            assumption['text'] = f'Using {first} to {last}.'
                            break
                if measure.get('scope') is None:
                    root_first, root_last = first, last
                # An explicitly selected publisher may be shown in its native
                # unit/definition. No conversion is requested or performed by
                # a native series or point selection; arithmetic paths retain
                # the scale guard. Selecting a row never converts its value.
                native_view = named is not None and all(s['op']=='select_point' for s in a['steps'])
                if not native_view and (chosen['conversion_scale'] != '1' or chosen['conversion_offset'] != '0'):
                    raise CompileError('CONVERSION_UNAVAILABLE')
                if native_view:
                    from .native import native_semantics
                    chosen['unit'] = native_semantics(cat, binding)['unit_code']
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
                bound_held = published_periods(cat, binding, historical_candidates)
                if not bound_held:
                    raise CompileError('NO_EVIDENCE')
                period_facts.append(PeriodCoverage('/period', tuple(axis), tuple(periods(freq,bound_held[0],bound_held[-1])), sid))
                value_periods = published_periods(cat, binding, historical_candidates, include_missing=False)
                horizon = value_periods[-1] if value_periods else None
                outputs.extend(output_periods(scoped, sid, horizon, last, metadata_horizon=bound_held[-1]))
                sources.append(dict(id=sid, metric_id=measure['metric'], metric_version_id=metric['id'],
                    binding_id=binding['binding_key'], binding_version_id=binding['id'], publisher_id=binding['publisher_id'],
                    comparability_class=binding['comparability_class'], unit_code=chosen['unit'], frequency=freq,
                    geos=list(geos), period_from=first, period_to=last))
                if any(g['from'].get('default') == 'repair.P-GEO-1' for g in a['geos']):
                    if not all(cell(cat, sources[-1], g['id'], p)['published']
                               for g in a['geos'] if g['from'].get('default') == 'repair.P-GEO-1' for p in axis):
                        raise CompileError('P-ENT-1', [dict(rule='P-ENT-1', severity='block', path='/geos',
                            message='The selected binding does not publish this aggregate scope.', user_sentence='This aggregate is unavailable.',
                            detail='Aggregate provenance must match selected binding coverage.', repairs=[], caveat=None, facts={}, fix_options=[])])
                if any(reference.is_aggregate(g) for g in geos):
                    assumptions.append(dict(code='PUBLISHED_AGGREGATE', text='Showing the publisher aggregate as published; its geographic scope differs from a country total.', material=True, alternative=None))
            first, last, freq = root_first, root_last, root_freq
            # All measures may override the implicit root period, including
            # checked undo candidates. Use the first resolved native scope for
            # pipeline metadata; each source retains its own range/frequency.
            if sources and (first is None or last is None):
                first, last, freq = (sources[0]['period_from'], sources[0]['period_to'], sources[0]['frequency'])
            identities=[(s['binding_version_id'],s['frequency'],s['period_from'],s['period_to'],tuple(s['geos'])) for s in sources]
            if len(identities)!=len(set(identities)):
                raise CompileError('APPEND_OVERLAP' if any(s['op']=='append' for s in a['steps']) else 'DUPLICATE_SOURCES')
            if len(geos) != len(set(geos)): raise CompileError('DUPLICATE_COUNTRIES')
            compared=comparison_geos(a,sources)
            ctx = replace(ctx, geos=tuple(dict.fromkeys((*geos,*compared))), periods=tuple(period_facts), missing_cells=tuple(missing),
                          aggregate_geos=tuple(g for g in compared if reference.is_aggregate(g)),
                          compares_countries=bool(compared), cell_count=max(ctx.cell_count, len(expected)))
        except CatalogueError as exc: raise CompileError(exc.code) from exc
    operations, endpoints = operation_facts(a, sources, cat, reference, allowed_operations=session.skill.operations)
    issues = tuple(i for i in issues if not i.path.startswith('/steps')) + tuple(i for i in frequency_issues(a,sources) if i.path.startswith('/steps'))
    needs = denominator_needs(a, sources, cat, registry.denominators)
    ctx = replace(ctx, operations=operations, endpoints=endpoints, frequency_issues=issues,
                  denominator_needs=needs, output_periods=tuple(outputs), ratio_pairs=registry.ratio_pairs)
    violations = evaluate(ctx, registry=registry)
    wire = [v.to_dict() | {'fix_options': []} for v in violations]
    if _options:
        from railway_engine.rules.options import populate_options
        populate_options(a, wire, session=session, sources=sources,
                         generate=_repairs, safe_alternative=_safe_alternative)
    blocked = [v for v in wire if v['severity'] == 'block']
    if blocked:
        if auto_repair:
            fix = next((f for v in blocked for f in v['fix_options'] if f['safe']), None)
            if fix:
                repaired = apply_patch(a, fix['patch'])
                repaired.setdefault('assumptions', []).append(dict(code='PERIOD_CLAMPED_TO_HELD' if fix['generator'] == 'clamp_period' else 'AGGREGATES_AS_REFERENCE',
                    text=fix['label'], material=True, alternative=session.alternatives[fix['id']]))
                return _compile_ask(repaired, session)
        raise CompileError(', '.join(v['rule'] for v in blocked), wire)
    # Preserve a published missing cell within a known series, while refusing
    # a catalogue with no numeric history at all for the selected sources.
    if observed == 0 and not any(published_periods(cat, cat._binding(source['binding_id']),
            source['geos'], include_missing=False) for source in sources):
        raise CompileError('NO_EVIDENCE')
    axis = periods(freq, first, last)
    shapes = compile_shapes(a, sources, cat)
    types = tuple(s.grain for s in shapes)
    if not any(s['op'] in ARITHMETIC_OPERATIONS or s.get('input') for s in a['steps']):
        _source_chain(a['steps'], sources, cat)
    for output in a['outputs']:
        if output['show'] == 'step' and output['step'] >= len(types): raise CompileError('OUTPUT_STEP_UNAVAILABLE')
    if any(g['id'] not in geos for g in a['highlight']): raise CompileError('HIGHLIGHT_OUTSIDE_SCOPE')
    if _options:
        for item, key in [(c, 'undo') for c in corrections] + [(s, 'alternative') for s in assumptions]:
            patch = item.get(key)
            if patch is None: continue
            candidate = session.candidate(apply_patch(a, patch))
            if candidate is None:
                if key == 'undo':
                    item['validation'] = 'needs_question'
                    item['recovery_options'] = _undo_recovery(a, session, sources)
                    if len(item['recovery_options']) < 2:
                        # Removing the sole interpreted entity cannot be an
                        # executable undo. Disclose the interpretation without
                        # inventing a second choice or blocking its held value.
                        assumptions.append(dict(code='ENTITY_READING', text=item['text'],
                            material=True, alternative=None))
                else: item[key] = None
        corrections = [c for c in corrections if c.get('validation') != 'needs_question'
                       or len(c['recovery_options']) >= 2]
    reading = [', '.join(cat.metrics[m['metric']]['label'] for m in a['measures']),
               ', '.join(reference.label(g) for g in geos), f'{first} to {last}',
               'yearly' if freq == 'A' else 'quarterly']
    if len(sources) > 1:
        reading.append('separate native definitions: '+', '.join(
            s['metric_id']+' ('+s['publisher_id']+'; '+s['comparability_class']+')' for s in sources))
    from railway_engine.rules.answer import filter_context, reading_context
    if a['steps']:
        reading.append(' then '.join(filter_context(step,shapes[i],cat)
            if step['op']=='filter' and step['field']=='value' else _operation_text(step)
            for i,step in enumerate(a['steps'])))
    if a['highlight']: reading.append('highlight '+', '.join(reference.label(g['id']) for g in a['highlight']))
    if refs: reading.append('reference lines '+', '.join(reference.label(g) for g in refs))
    understood = '; '.join(reading)+'.'
    notes = reading_context(a,sources,cat)
    if notes:
        understood += ' '+' '.join(notes)
    return Pipeline(json.dumps(a,sort_keys=True), digest(cat.snapshot), registry.digest, session.skill.sha256, tuple(sources), geos, refs,
        tuple(g['id'] for g in a['highlight']), first, last, freq, tuple(a['steps']), types, tuple(a['outputs']), tuple(expected),
        dict(expected=len(expected), observed=observed, missing=[asdict(m) for m in missing]), set_proof, tuple(corrections),
        tuple(assumptions), tuple(a['not_applied']), understood, tuple(wire), shapes,
        calculations_sha256(), membership_data(reference, (*geos, *refs), last))

def _safe_alternative(plan, session):
    """An automatic choice must leave a distinct, checked way forward."""
    for generator in ('show_native_separately', 'common_endpoints'):
        for _, patch in _repairs(generator, {}, plan.ask, session.cat, session.reference, plan.sources):
            if session.candidates >= 32: return None
            candidate = session.candidate(apply_patch(plan.ask, patch))
            if candidate is not None and candidate.sha256 != plan.sha256:
                return patch
    return None


def _undo_recovery(a, session, sources):
    """Keep the rejected undo visible and offer bounded, compiled choices.

    Choices are patches on the stored original Ask. They never claim the undo
    succeeded, and never acquire an entity from untrusted model text.
    """
    choices, seen = [], set()
    cat, reference = session.cat, session.reference
    # Keeping the explicitly disclosed reading is itself a reversible choice.
    candidates = [('Keep this reading', {})]
    candidates.extend(_repairs('show_native_separately', {}, a, cat, reference, ()))
    candidates.extend(_repairs('common_endpoints', {}, a, cat, reference, sources))
    for label, patch in candidates:
        candidate = session.candidate(apply_patch(a, patch))
        if candidate is None or candidate.sha256 in seen: continue
        seen.add(candidate.sha256)
        choices.append(dict(id=digest(patch)[:16], label=label, patch=patch, safe=False,
                            generator='undo_recovery', pipeline_sha256=candidate.sha256))
    # If the original was already native, offer explicit available periods.
    for bound in ('from', 'to'):
        if len(choices) >= 2 or session.candidates >= 32: break
        period = a['period'].get(bound)
        if not period: continue
        patch = _period_patch(a, period, period) | {'steps':[], 'outputs':[{'show':'series'}]}
        candidate = session.candidate(apply_patch(a, patch))
        if candidate is None or candidate.sha256 in seen: continue
        seen.add(candidate.sha256)
        choices.append(dict(id=digest(patch)[:16], label='Show '+period, patch=patch, safe=False,
                            generator='undo_recovery', pipeline_sha256=candidate.sha256))
    if len(choices) < 2 and sources and 'select_point' in session.skill.operations:
        period = sources[0]['period_to']
        patch = {'steps':[{'op':'select_point', 'period':period}], 'outputs':[{'show':'step','step':0}]}
        candidate = session.candidate(apply_patch(a, patch))
        if candidate is not None and candidate.sha256 not in seen:
            choices.append(dict(id=digest(patch)[:16], label='Show a value table for '+period,
                                patch=patch, safe=False, generator='undo_recovery', pipeline_sha256=candidate.sha256))
    return choices[:4]


def _native_patch(a):
    removed = [dict(text=_operation_text(s) if s['op'] in EXECUTABLE_OPERATIONS else s['op'],
                    why='unsupported_operation') for s in a['steps']]
    return {'steps':[], 'outputs':[{'show':'series'}], 'not_applied':a['not_applied']+removed}


def _period_patch(a, first, last):
    # ask-field-merge/1 cannot delete a non-nullable anchor. Preserve an anchored
    # scope; candidate compilation decides whether the selected step fits it.
    if a['period'].get('anchor'): return {}
    return {'period':{'from':first, 'to':last, 'origin':deepcopy(a['period']['origin'])}}


def _period_position(label):
    """Distance on a typed annual/quarterly period axis (never user text)."""
    year, separator, quarter = label.partition('-Q')
    return int(year)*4 + int(quarter)-1 if separator else int(year)*4


def _aggregate_origin(a, cat, reference, geo):
    """The single repair default is admitted only for covered catalogue aggregates."""
    if not reference.is_aggregate(geo) or len(a['measures']) != 1: return False
    metric = cat.metrics.get(a['measures'][0]['metric'])
    if metric is None: return False
    for binding in cat.bindings.values():
        if binding['metric_id'] != metric['id'] or binding['frequency'] != a['frequency']['value']: continue
        if a['publisher'] and binding['publisher_id'] != a['publisher']['id']: continue
        source = dict(binding_id=binding['binding_key'])
        first, last = a['period'].get('from'), a['period'].get('to')
        if not first or not last:
            ids = {s['id'] for s in cat._series(binding)}
            held = sorted({o['period_key'] for o in cat.snapshot['observations'] if o['series_id'] in ids})
            if not held: continue
            first, last = (held[-1],held[-1]) if a['period'].get('anchor')=='latest' else (held[0],held[-1])
        try: axis = periods(binding['frequency'], first, last)
        except CatalogueError: return False
        if axis and all(cell(cat, source, geo, p)['published'] for p in axis): return True
    return False


def _repairs(generator, violation, a, cat, reference, sources):
    """Generate patches only for names declared by the validated rule pack."""
    if generator in ('absolute_values', 'rank_absolute') and a.get('normalization'):
        kind = a['normalization']['kind']
        omission = dict(text=kind+' normalization', why='unsupported_operation')
        patch = {'normalization': None, 'not_applied': a['not_applied']+[omission]}
        if generator == 'absolute_values':
            yield 'Use absolute values; '+kind+' normalization is not applied', patch
        elif len(sources) == 1:
            source = sources[0]
            held = published_periods(cat, cat._binding(source['binding_id']), source['geos'])
            within = [p for p in held if source['period_from'] <= p <= source['period_to']]
            if within:
                period = within[-1]
                yield 'Rank absolute values for '+period+'; '+kind+' normalization is not applied', (
                    _native_patch(a) | _period_patch(a, period, period) | patch |
                    {'steps': [{'op':'select_point','period':period}, {'op':'rank','order':'desc'}],
                     'outputs': [{'show':'step','step':1}],
                     'not_applied': _native_patch(a)['not_applied']+[omission]})
    if generator == 'published_series' and sources:
        axes = [set(published_periods(cat, cat._binding(s['binding_id']), s['geos'])) for s in sources]
        held = sorted(set.intersection(*axes)) if axes else []
        within = [p for p in held if sources[0]['period_from'] <= p <= sources[0]['period_to']]
        use = within or held
        if use:
            omitted = dict(text='Requested period '+sources[0]['period_from']+' to '+sources[0]['period_to']+
                           '; using published history '+use[0]+' to '+use[-1]+'.', why='unsupported_operation')
            patch = _native_patch(a) | _period_patch(a, use[0], use[-1])
            patch['not_applied'].append(omitted)
            yield 'Show published series '+use[0]+' to '+use[-1]+'; future values are not produced', patch
    if generator in ('use_published_aggregate', 'rank_members', 'median_across') and len(sources) == 1:
        period = next((s['period'] for s in reversed(a['steps']) if s['op']=='select_point'), sources[0]['period_to'])
        patch = _native_patch(a) | _period_patch(a, period, period) | {'references':[], 'highlight':[]}
        if generator in ('rank_members', 'median_across'):
            patch.update(geos=[g for g in a['geos'] if not reference.is_aggregate(g['id'])],
                         steps=[{'op':'select_point','period':period},
                                {'op':'rank','order':'desc'} if generator == 'rank_members'
                                else {'op':'aggregate','fn':'median','across':'geo'}],
                         outputs=[{'show':'step','step':1}])
            label = ('Show the requested countries ranked for ' if generator == 'rank_members'
                     else 'Show the median across requested countries for ')
            yield label+period+'; no total is computed', patch
        else:
            binding = cat._binding(sources[0]['binding_id'])
            for geo in cat._geos(binding):
                if not reference.is_aggregate(geo) or not cell(cat, sources[0], geo, period)['published']: continue
                yield 'Show '+reference.label(geo)+' as published for '+period+'; different geographic scope', patch | {
                    'geos':[{'id':geo, 'from':{'default':'repair.P-GEO-1'}}], 'geo_set':None,
                    'steps':[{'op':'select_point','period':period}], 'outputs':[{'show':'step','step':0}]}
    if generator in ('show_native_separately', 'allowed_native_output'):
        if a['steps']:
            labels = [s['metric_id']+' ('+s['publisher_id']+'; '+s['comparability_class']+')' for s in sources]
            yield 'Show native series separately'+(': '+', '.join(labels) if labels else ''), _native_patch(a)
    if generator == 'annual_binding':
        patch = {'frequency':{'value':'A', 'origin':deepcopy(a['frequency']['origin'])}, 'steps':deepcopy(a['steps']),
                 'period':deepcopy(a['period'])}
        for value in (patch['period'], *patch['steps']):
            for key in ('from', 'to', 'period', 'base_period'):
                if key in value and value[key] is not None:
                    value[key] = value[key][:4]
        patch['not_applied'] = a['not_applied']+[dict(text='Requested frequency or period labels; using published annual periods.', why='unsupported_operation')]
        yield 'Use held annual values for these years', patch
    if generator == 'common_endpoints' and sources:
        axes = []
        for source in sources:
            binding = cat._binding(source['binding_id'])
            held = {o['period_key'] for s in cat._series(binding) for o in cat.snapshot['observations'] if o['series_id']==s['id']}
            for geo in source['geos']:
                axes.append({p for p in held if (state := cell(cat, source, geo, p))['published']
                             and not state['partial'] and not state['zero']})
        common = sorted(set.intersection(*axes)) if axes else []
        steps = deepcopy(a['steps'])
        for step in steps:
            if 'base_period' in step and common:
                step['base_period'] = min(common, key=lambda p:(abs(_period_position(p)-_period_position(step['base_period'])), p))
            if 'from' in step and 'to' in step and len(common) >= 2:
                pairs = ((start, end) for start in common for end in common if start < end)
                start, end = min(pairs, key=lambda pair:(abs(_period_position(pair[0])-_period_position(step['from']))+
                                                        abs(_period_position(pair[1])-_period_position(step['to'])), pair))
                step.update({'from':start, 'to':end})
        if common and steps != a['steps']:
            bounds = [s[k] for s in steps for k in ('from','to','base_period','period') if k in s]
            last = max([sources[0]['period_to'], *bounds]) if all(s['op']=='rescale.index_base' for s in steps) else max(bounds)
            yield 'Use nearest jointly published endpoints, '+min(bounds)+' to '+last, {'steps':steps} | _period_patch(a,min(bounds),last)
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
                patch = {'geos':remaining,
                    'not_applied':a['not_applied']+[{'text':geo['from'].get('heard',geo['id']),'why':'territory_not_held' if generator=='drop_not_held' else 'not_understood'}]}
                yield 'Drop '+geo['id']+' and state it is not applied', patch
                if a['steps']:
                    native = _native_patch(a)
                    yield 'Drop '+geo['id']+' and show the remaining native series', patch | native | {
                        'not_applied':patch['not_applied']+native['not_applied'][len(a['not_applied']):]}
    if generator == 'move_aggregates_to_reference':
        aggregates = [g for g in a['geos'] if reference.is_aggregate(g['id'])]
        if not aggregates and any(s.get('input') or s['op']=='append' for s in a['steps']):
            yield 'Show native countries and publisher references; the aggregate ranking is not applied', _native_patch(a)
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
            yield f'Use common published period {first} to {last}', _period_patch(a,first,last) | {'steps':steps}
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
                'not_applied':_native_patch(a)['not_applied']}
    if generator == 'named_set' and a['geo_set']:
        groups = reference.sets.get('groups', reference.sets.get('sets', []))
        identifiers = sorted(groups) if isinstance(groups, dict) else sorted(g.get('id', g.get('key')) for g in groups)
        for ident in identifiers:
            if ident != a['geo_set']['id']:
                yield 'Use country set '+ident, {'geo_set':dict(a['geo_set'], id=ident)}
