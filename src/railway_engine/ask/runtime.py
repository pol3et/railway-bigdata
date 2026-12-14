"""Scoped, short transactions for the statistics turn; no model or CLI reads."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from typing import TYPE_CHECKING

from psycopg.errors import SerializationFailure
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb

from railway_engine.calculations import CalculationError
from railway_engine.calculations.contracts import validator
from railway_engine.catalogue import Catalogue
from railway_engine.catalogue.lookup import CatalogueLookup, load_lookup_data
from railway_engine.catalogue.service import periods
from railway_engine.tools.evidence import snapshot as evidence_snapshot
from railway_engine.tools.evidence.capture_refs import pack
from .catalogue import ReferenceData
from .compile import CompileError, Pipeline, compile_ask, digest, validate_proposal

if TYPE_CHECKING:
    from railway_engine.rules.types import SkillPolicy


@dataclass(frozen=True)
class CatalogueTurn:
    catalogue: dict
    lookup_data: dict
    lookup_sha256: str
    source_asof: str
    system_asof: str


@dataclass(frozen=True)
class PlannedPipeline:
    """Checked values at the admitted cut, without a persisted manifest."""
    pipeline: Pipeline
    snapshot: dict


@dataclass(frozen=True)
class FrozenPipeline:
    pipeline: Pipeline
    snapshot: dict
    manifest_handle: str


def _idle(db):
    if db.info.transaction_status != TransactionStatus.IDLE:
        raise CalculationError('INVALID_ARGUMENT', 'Statistics preparation requires an idle connection.')


def _guard(db, ctx, expires_at, cancel):
    if cancel is not None and cancel.is_set():
        raise TimeoutError('Statistics turn cancelled')
    evidence_snapshot.guard(db, ctx, expires_at)


def _read_catalogue(db, ctx, selectors):
    return db.execute('SELECT agent_v.ask_catalogue(%s,%s)', (Jsonb(ctx), Jsonb(selectors))).fetchone()[0]


def planning_context(db, ctx, *, expires_at, cancel=None):
    _idle(db)
    with db.transaction():
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        _guard(db, ctx, expires_at, cancel)
        cat = _read_catalogue(db, ctx, [])
        assets = load_lookup_data()
        cat['lookup_data'] = deepcopy(assets)
        _guard(db, ctx, expires_at, cancel)
    return CatalogueTurn(cat, assets, digest(assets), ctx['source_asof'], ctx['system_asof'])


def _lookup(turn, ctx):
    if (turn.source_asof != ctx['source_asof'] or turn.system_asof != ctx['system_asof']
            or digest(turn.lookup_data) != turn.lookup_sha256
            or turn.catalogue.get('lookup_data') != turn.lookup_data):
        raise CompileError('LOOKUP_SNAPSHOT_MISMATCH')
    return CatalogueLookup(turn.catalogue, require_pinned=True)


def _geos(lookup, metric, explicit, geo_set, references, period, frequency):
    members = []
    if geo_set == 'all_reporting':
        m = lookup.cat.metrics.get(metric)
        members = sorted({geo for b in lookup.cat.bindings.values() if m and b['metric_id'] == m['id']
                          and b['frequency'] == frequency for geo in lookup.cat._geos(b)
                          if geo in lookup.country_codes})
    elif geo_set in lookup.sets:
        members = ReferenceData.from_lookup(lookup).members(geo_set, period or '9999')
    geos = list(dict.fromkeys([*explicit, *members, *references]))
    if len(geos) > 40:
        raise CalculationError('ROW_LIMIT_EXCEEDED', 'The request exceeds 40 countries; narrow the request.')
    return geos


def catalogue_lookup(db, ctx, turn, name, arguments, *, expires_at, cancel=None):
    if name not in ('catalogue_search', 'catalogue_coverage'):
        raise CalculationError('INVALID_ARGUMENT', 'Unknown catalogue tool.')
    validator(f'tools/{name}.model.schema.json').validate(arguments)
    lookup = _lookup(turn, ctx)
    _idle(db)
    with db.transaction():
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        _guard(db, ctx, expires_at, cancel)
        if name == 'catalogue_search':
            result = {'results':[item | {'candidates':lookup.catalogue_search(**item)} for item in arguments['lookups']]}
        else:
            geos = _geos(lookup, arguments['metric'], arguments['geos'] or [], arguments['geo_set'], [],
                         arguments['period_to'], arguments['frequency'])
            geos = list(dict.fromkeys(lookup.iso_codes.get(g, g) for g in geos))
            if not geos:
                raise CompileError('NO_COUNTRIES')
            cat = _read_catalogue(db, ctx, [dict(metric_id=arguments['metric'], geos=geos,
                period_from=arguments['period_from'], period_to=arguments['period_to'],
                frequency=arguments['frequency'], publisher_id=None)])
            cat['lookup_data'] = deepcopy(turn.lookup_data)
            result = CatalogueLookup(cat, require_pinned=True).catalogue_coverage(**arguments)
        _guard(db, ctx, expires_at, cancel)
    return result


def _selectors(ask, lookup):
    selected = []
    publisher = ask['publisher']['id'] if ask['publisher'] else None
    # Invalid IDs remain untouched in the Ask for P-ID-1. Only held publisher
    # UUIDs may narrow SQL, so an unknown model ID cannot become a driver error.
    held_publishers = {b['publisher_id'] for b in lookup.cat.bindings.values()}
    publisher_selector = publisher if publisher in held_publishers else None
    for measure in ask['measures']:
        scoped = ask | (measure.get('scope') or {})
        geos = _geos(lookup, measure['metric'], [g['id'] for g in ask['geos']],
            ask['geo_set']['id'] if ask['geo_set'] else None, [g['id'] for g in ask.get('references', [])],
            scoped['period'].get('to'), scoped['frequency']['value'])
        if not geos:
            # The bounded routing card has no values. Keep invalid/empty IDs in
            # the Ask so the compiler supplies its typed entity/scope diagnosis.
            return []
        selected.append(dict(metric_id=measure['metric'], geos=geos, period_from=scoped['period'].get('from'),
            period_to=scoped['period'].get('to'), frequency=scoped['frequency']['value'],
            publisher_id=publisher_selector))
    return selected


def _cells(plan, cat):
    cells = []
    for source in plan.sources:
        binding = cat._binding(source['binding_id'])
        for geo in dict.fromkeys([*source['geos'], *plan.reference_geos]):
            series = [s for s in cat._series(binding) if s['dimensions'][binding['dimension_map']['geo']] == geo]
            if len(series) != 1:
                raise CompileError('RESULT_SCOPE: no unique native series')
            cells.extend(dict(binding_version_id=binding['id'], series_id=series[0]['id'], geo=geo, period=p)
                         for p in periods(source['frequency'], source['period_from'], source['period_to']))
    cells = list({digest(cell):cell for cell in cells}.values())
    if len(cells) > 50000:
        raise CalculationError('ROW_LIMIT_EXCEEDED', 'The request exceeds 50,000 cells; narrow the request.')
    return cells


def _candidate_cells(cat, selectors):
    """Hydrate held history in the requested scope before checking alternatives.

    Metadata witnesses outside the requested countries remain value-free. SQL
    supplies complete bounded history, and its exact-cell reader validates each
    accepted binding/series pair again under the same repeatable-read cut.
    """
    by_series = {}
    for observation in cat.snapshot['observations']:
        by_series.setdefault(observation['series_id'], set()).add(observation['period_key'])
    cells = {}
    for selector in selectors:
        metric = cat.metrics.get(selector['metric_id'])
        if metric is None:
            continue  # The original Ask still reaches P-ID-1.
        for binding in cat.bindings.values():
            if (binding['metric_id'] != metric['id'] or binding['frequency'] != selector['frequency']
                    or selector['publisher_id'] is not None and binding['publisher_id'] != selector['publisher_id']):
                continue
            for series in cat._series(binding):
                geo = series['dimensions'][binding['dimension_map']['geo']]
                if geo not in selector['geos']:
                    continue
                for period in sorted(by_series.get(series['id'], ())):
                    cell = dict(binding_version_id=binding['id'], series_id=series['id'], geo=geo, period=period)
                    cells[digest(cell)] = cell
                    if len(cells) > 50000:
                        raise CalculationError('ROW_LIMIT_EXCEEDED', 'Repair coverage exceeds 50,000 cells; narrow the request.')
    return [cells[key] for key in sorted(cells)]


def _manifest(ctx, cat, rows):
    identities = {key:sorted({item['id'] for item in cat[key]})
                  for key in ('metrics','bindings','semantics','policies','terms','series')}
    identities['rules'] = [dict(policy_id=r['policy_id'], ordinal=r['ordinal']) for r in cat['rules']]
    representations = {key:[] for key in ('documents','passages','pages','tables','cells','chunks',
        'chunk_passages','embeddings','document_manifests')}
    representations.update(records=sorted({r['record_id'] for r in rows}),
        evidence=sorted({r['evidence_id'] for r in rows}),
        input_manifests=sorted({r['input_manifest_sha'] for r in rows}))
    return dict(version=2, source_asof=ctx['source_asof'], system_asof=ctx['system_asof'], catalogue=identities,
        readings=sorted({r['reading_id'] for r in rows}),
        captures=[{key:r[key] for key in ('record_id','reading_id','fetch_id')} for r in rows],
        decisions=[], selected_results=[], representations=representations)


def _prepare_statistics(db, ctx, turn, ask, *, question, trusted_context, skill: SkillPolicy,
                       expires_at, cancel=None):
    if skill is None or skill.skill_id != ask.get('skill'):
        raise CompileError('SKILL_POLICY_MISMATCH')
    lookup = _lookup(turn, ctx)
    reference = ReferenceData.from_lookup(lookup)
    ask = reference.native_aggregate_scope(ask)
    # Publisher still constrains compilation. Hydrate accepted alternatives in
    # the same bounded geography/metric/history scope so explicit-source asks
    # can receive genuine gap offers too.
    selectors = [selector | {'publisher_id':None} for selector in _selectors(ask, lookup)]
    _guard(db, ctx, expires_at, cancel)
    cat = _read_catalogue(db, ctx, selectors)
    cat['lookup_data'] = deepcopy(turn.lookup_data)
    kwargs = dict(question=question, trusted_context=trusted_context, reference=reference, skill=skill)
    # A provisional Ask can itself be rule-blocked (normalization/future
    # period). Read bounded requested history first so the original Ask's
    # normal compiler can issue genuinely value-checked alternatives.
    selected = _candidate_cells(Catalogue(cat), selectors)
    _guard(db, ctx, expires_at, cancel)
    read = db.execute('SELECT agent_v.ask_cells(%s,%s)', (Jsonb(ctx), Jsonb(selected))).fetchone()[0]
    rows = {(r['series_id'],r['period_key']):r for r in read['observations']}
    if set(rows) != {(c['series_id'],c['period']) for c in selected}:
        raise CompileError('COVERAGE_INCOMPLETE')
    cat['observations'] = [o | rows.get((o['series_id'],o['period_key']), {}) for o in cat['observations']]
    cat['captures'] = read['captures']
    final = compile_ask(ask, cat, **kwargs)
    known = {(o['series_id'],o['period_key']) for o in cat['observations']}
    required = {(c['series_id'],c['period']) for c in _cells(final, Catalogue(cat))} & known
    if not required <= set(rows):
        raise CompileError('COMPILE_SCOPE_CHANGED')
    return final, cat, read


def preview_statistics(db, ctx, turn, ask, *, question, trusted_context, skill: SkillPolicy,
                       expires_at, cancel=None):
    validate_proposal(ask)
    _idle(db)
    with db.transaction():
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        final, cat, _ = _prepare_statistics(db, ctx, turn, ask, question=question,
            trusted_context=trusted_context, skill=skill, expires_at=expires_at, cancel=cancel)
    return PlannedPipeline(final, cat)


def compile_statistics(db, ctx, turn, ask, *, question, trusted_context, skill: SkillPolicy,
                       expires_at, cancel=None):
    validate_proposal(ask)
    # A lifecycle heartbeat can update run_control after our repeatable-read
    # cut. Only a fresh transaction can acquire the write fence in that case.
    for attempt in range(3):
        try:
            return _compile_statistics_once(db, ctx, turn, ask, question=question,
                trusted_context=trusted_context, skill=skill, expires_at=expires_at, cancel=cancel)
        except SerializationFailure:
            if attempt == 2:
                raise


def _compile_statistics_once(db, ctx, turn, ask, *, question, trusted_context, skill,
                             expires_at, cancel):
    _idle(db)
    with db.transaction():
        db.execute('SET TRANSACTION ISOLATION LEVEL REPEATABLE READ')
        _guard(db, ctx, expires_at, cancel)
        final, cat, read = _prepare_statistics(db, ctx, turn, ask, question=question,
            trusted_context=trusted_context, skill=skill, expires_at=expires_at, cancel=cancel)
        manifest = _manifest(ctx, cat, read['observations'])
        extra = dict(manifest=manifest, widget_selection={}, snapshot_data=pack([cat,read['captures']], compress=True),
                     pipeline_sha256=final.sha256,
                     task_id=ctx['task_id'], evidence_manifest_sha='0'*64)
        _guard(db, ctx, expires_at, cancel)
        # A stable per-pipeline key separates manifest and result writes.
        saved_ctx = ctx | {'idempotency_key':f"{ctx['agent_run_id']}:ask:{final.sha256}:manifest"}
        handle = evidence_snapshot._persist(db, saved_ctx, manifest, read['observations'], extra, expires_at, cancel)
        _guard(db, ctx, expires_at, cancel)
    return FrozenPipeline(final, cat, handle)
