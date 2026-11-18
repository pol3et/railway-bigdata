"""One host option type with projections to the frozen violation/store wires.

Model/client input never establishes a proof. Compile and coverage checks create
options; consumers of a violation verify its exact certificate join. Chip clicks
must still recompile against fresh coverage in the owning runtime/store lane.
"""
from copy import deepcopy
from dataclasses import asdict, dataclass
from itertools import combinations, islice
from uuid import uuid4

from jsonschema import ValidationError

from railway_engine.calculations.contracts import validator
from .facts import output_coverage
from .types import MissingCell


@dataclass(frozen=True, slots=True)
class CoverageCheck:
    status: str
    snapshot_sha256: str
    rules_sha256: str
    skill_sha256: str
    expected_cells: int
    observed_cells: int
    output_cells: int
    usable_output_cells: int
    missing: tuple[MissingCell, ...]


@dataclass(frozen=True, slots=True)
class FixOption:
    id: str
    rule: str
    path: str
    user_sentence: str
    label: str
    patch: dict
    safe: bool
    generator: str
    pipeline_sha256: str
    coverage: CoverageCheck

    def to_dict(self):
        value = asdict(self)
        value['coverage']['missing'] = list(value['coverage']['missing'])
        return value

    def wire(self):
        value = self.to_dict()
        return {key: value[key] for key in ('id','label','patch','safe','generator','pipeline_sha256')}


def _validate(value):
    from railway_engine.ask.compile import digest
    validator('schema/rule-fix-option.schema.json').validate(value)
    c = value['coverage']
    if (value['id'] != digest(value['patch'])[:16]
            or not 0 < c['observed_cells'] <= c['expected_cells']
            or not 0 < c['usable_output_cells'] <= c['output_cells']):
        raise ValueError('Invalid checked option identity or coverage counts')
    complete = (c['observed_cells'] == c['expected_cells']
                and c['usable_output_cells'] == c['output_cells'] and not c['missing'])
    if (c['status'] == 'complete') != complete:
        raise ValueError('Invalid checked option coverage status')


def options_from_violation(violation: dict) -> tuple[FixOption, ...]:
    """Read the frozen six-field wire and join its host certificate exactly."""
    raw = violation['fix_options']
    entries = violation.get('facts', {}).get('fix_option_coverage', [])
    try:
        ids = [v['id'] for v in raw]
        certificate_ids = [v['id'] for v in entries]
        if (len(raw) > 4 or len(ids) != len(set(ids)) or len(entries) != len(set(certificate_ids))
                or set(ids) != set(certificate_ids)):
            raise ValueError('Checked option certificate ID join differs')
        certificates = {v['id']: v['coverage'] for v in entries}
        result = []
        for option in raw:
            if set(option) != {'id','label','patch','safe','generator','pipeline_sha256'}:
                raise ValueError('Frozen fix option wire differs')
            value = deepcopy(option) | {k: violation[k] for k in ('rule','path','user_sentence')}
            value['coverage'] = deepcopy(certificates[option['id']])
            _validate(value)
            coverage = value.pop('coverage')
            coverage['missing'] = tuple(MissingCell(**m) for m in coverage['missing'])
            result.append(FixOption(**value, coverage=CoverageCheck(**coverage)))
        return tuple(result)
    except (KeyError, TypeError, ValidationError) as exc:
        raise ValueError('Invalid checked option certificate') from exc


def to_store_offer(option: FixOption, *, kind: str) -> dict:
    if kind not in ('undo','alternative','suggestion','question_option'):
        raise ValueError('Unknown stored offer kind')
    _validate(option.to_dict())
    return dict(patch_id=str(uuid4()), kind=kind, label=option.label, patch_format='ask-field-merge/1',
                patch=deepcopy(option.patch), validation='compiled',
                proof=[dict(patch=deepcopy(option.patch), pipeline_sha256=option.pipeline_sha256,
                           snapshot_sha256=option.coverage.snapshot_sha256,
                           observed_cells=option.coverage.observed_cells)])


def checked_options(ask, violations, *, snapshot, reference, question, trusted_context, skill) -> tuple[FixOption, ...]:
    from railway_engine.ask.compile import CompileError, compile_ask
    try:
        actual = compile_ask(ask, snapshot, reference=reference, question=question,
                             trusted_context=trusted_context, skill=skill).violations
    except CompileError as exc:
        actual = exc.violations
    wanted = {(v['rule'], v['path']) for v in violations}
    return tuple(option for v in actual if (v['rule'], v['path']) in wanted
                 for option in options_from_violation(v))


def _coverage(plan, cat):
    outputs = output_coverage(plan, cat)
    if not outputs['usable']:
        raise ValueError('Every requested output needs a usable cell')
    missing = tuple(MissingCell(**v) for v in [*plan.coverage['missing'], *outputs['missing']])
    complete = (plan.coverage['expected'] == plan.coverage['observed']
                and outputs['output_cells'] == outputs['usable_output_cells'] and not missing)
    return CoverageCheck('complete' if complete else 'partial', plan.snapshot_sha256,
                         plan.rules_sha256, plan.skill_sha256, plan.coverage['expected'], plan.coverage['observed'],
                         outputs['output_cells'], outputs['usable_output_cells'], missing)


def _merge(left, right):
    """Combine compatible writes; arrays replace, except omissions form a union."""
    result = deepcopy(left)
    for key, value in right.items():
        if key == 'not_applied':
            merged = result.setdefault(key, [])
            merged.extend(deepcopy(v) for v in value if v not in merged)
        elif key not in result:
            result[key] = deepcopy(value)
        elif isinstance(value, dict) and isinstance(result[key], dict):
            merged = _merge(result[key], value)
            if merged is None: return None
            result[key] = merged
        elif result[key] != value:
            return None
    return result


def populate_options(ask, violations, *, session, sources, generate, safe_alternative):
    """Shared compile budget covers direct, combined, automatic and undo repairs."""
    from railway_engine.ask.compile import apply_patch, digest
    has_blocks = any(v['severity'] == 'block' for v in violations)
    pool, seen = [], set()

    def offer(plan, label, patch, safe, generator, targets):
        ident = digest(patch)[:16]
        coverage = _coverage(plan, session.cat)
        if safe:
            alternative = safe_alternative(plan, session)
            safe = alternative is not None
            if safe: session.alternatives[ident] = alternative
        for value in targets:
            if len(value['fix_options']) >= 4 or any(o['id'] == ident for o in value['fix_options']):
                continue
            option = FixOption(ident, value['rule'], value['path'], value['user_sentence'], label,
                               deepcopy(patch), safe, generator, plan.sha256, coverage)
            _validate(option.to_dict())
            value['fix_options'].append(option.wire())
            value['facts'].setdefault('fix_option_coverage', []).append(dict(id=ident, coverage=option.to_dict()['coverage']))

    for value in violations:
        if has_blocks and value['severity'] != 'block': continue
        for repair in value['repairs']:
            if repair['generator'] == 'median_across' and 'aggregate' not in session.skill.operations:
                continue
            proposals = generate(repair['generator'], value, ask, session.cat, session.reference, sources)
            for label, patch in islice(proposals, max(0, 32-session.proposals)):
                session.proposals += 1
                if session.candidates >= 24 or len(value['fix_options']) >= 4: break
                try: validator('schema/ask.schema.json#/$defs/Patch').validate(patch)
                except ValidationError: continue
                ident = digest(patch)
                # Moving a reference out of a calculation may require dropping
                # steps. That is a disclosed alternative, never an automatic fix.
                safe = repair['safe'] and not (repair['generator']=='move_aggregates_to_reference' and 'steps' in patch)
                if ident not in seen:
                    seen.add(ident)
                    pool.append((label, patch, safe, repair['generator']))
                compiled = session.candidate(apply_patch(ask, patch))
                if compiled is None: continue
                if repair['generator'] == 'use_published_aggregate' and (
                        len(compiled.sources) != 1 or len(sources) != 1
                        or any(compiled.sources[0][k] != sources[0][k] for k in
                               ('binding_version_id','metric_version_id','publisher_id','comparability_class'))):
                    continue
                offer(compiled, label, patch, safe, repair['generator'], [value])
    # Combine compatible primitives, never recursively generate more options.
    # At most 32 distinct compiles including the direct and safe-alternative work.
    targets = [v for v in violations if v['severity'] == 'block' and not v['fix_options']]
    if not targets: return
    for count in (2, 3):
        for group in combinations(pool, count):
            if session.candidates >= 32: return
            patch = {}
            for _, candidate, _, _ in group:
                patch = _merge(patch, candidate)
                if patch is None: break
            if patch is None or digest(patch) in seen: continue
            seen.add(digest(patch))
            try: validator('schema/ask.schema.json#/$defs/Patch').validate(patch)
            except ValidationError: continue
            compiled = session.candidate(apply_patch(ask, patch))
            if compiled is None: continue
            offer(compiled, '; '.join(v[0] for v in group), patch, all(v[2] for v in group),
                  '+'.join(v[3] for v in group), targets)
            if all(len(v['fix_options']) >= 4 for v in targets): return
