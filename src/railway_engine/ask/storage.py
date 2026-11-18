"""Persist checked Pipeline outputs with native source and cell lineage metadata."""
from copy import deepcopy
from dataclasses import dataclass, asdict
from decimal import Decimal

from railway_engine.catalogue import Catalogue
from railway_engine.catalogue.lookup import CatalogueLookup
from railway_engine.db.serving import ServingStore
from railway_engine.rules.answer import answer_policy
from railway_engine.tools.evidence import snapshot as evidence_snapshot
from railway_engine.widgets.versions.storage import source_metadata, project_lineage, read_complete
from .compile import CompileError, digest
from .execute import execute_pipeline, _native, _columns_for, checked_arithmetic_source
from .arithmetic import inputs_for
from railway_engine.calculations.arithmetic import OPERATIONS as ARITHMETIC_OPERATIONS, cell_metadata
from .runtime import _guard, _idle
from .catalogue import ReferenceData


@dataclass(frozen=True)
class StoredAnalysis:
    answer: dict
    sources: list
    steps: list
    references: list
    citations: list


def native_arguments(plan, source, geos):
    return dict(metric_id=source['metric_id'], binding_id=source['binding_id'], geo=list(geos),
        frequency=source['frequency'], period_from=source['period_from'], period_to=source['period_to'],
        rollup_to=None, dim1=None, values1=[], dim2=None, values2=[], group_by=['geo'],
        as_of=None, other_publishers='none')


def execute_statistics(db, ctx, frozen, *, expires_at, cancel=None):
    plan, snap = frozen.pipeline, frozen.snapshot
    if digest(snap) != plan.snapshot_sha256:
        raise CompileError('SNAPSHOT_MISMATCH')
    _idle(db)
    with db.transaction():
        _guard(db, ctx, expires_at, cancel)
        manifest = evidence_snapshot.load(db, ctx, frozen.manifest_handle)
        if digest(manifest['catalogue']) != plan.snapshot_sha256:
            raise CompileError('SNAPSHOT_MISMATCH')
        registered = read_complete(ServingStore(db), ctx, frozen.manifest_handle)
        if registered['render_tables'].get('pipeline_sha256') != plan.sha256:
            raise CompileError('PIPELINE_MISMATCH')
        answer = execute_pipeline(plan, snap, db)
        cat = Catalogue(snap)
        reference = ReferenceData.from_lookup(CatalogueLookup(snap))
        store = ServingStore(db)
        native = [_native(plan, snap, binding) for binding in plan.sources]
        refs = [_native(plan, snap, binding, references=True) for binding in plan.sources] if plan.reference_geos else []
        citations = {c['evidence_id']:c for c in answer['citations']}
        captures = {c['record_id']:c for c in snap['captures']}
        descriptions = {}
        rank_contexts = {}

        def save(result, source, binding, kind, key, *, step=None, inputs=()):
            used = {e for row in result['table'] for e in row['evidence_ids']}
            records = {edge['record_id'] for edges in result['row_lineage'].values() for edge in edges}
            geos = tuple(dict.fromkeys(row['values']['geo'] for row in source.table if 'geo' in row['values']))
            args = native_arguments(plan, binding, geos if kind == 'stats_query' else binding['geos'])
            chosen = cat.select_binding(args['metric_id'], args['geo'], args['frequency'], args['period_from'],
                args['period_to'], binding_id=args['binding_id']) | {'geos':args['geo']}
            from .native import native_semantics
            native_unit = native_semantics(cat, cat._binding(binding['binding_id']))
            chosen.update(unit=native_unit['unit_code'], scale_to_base=native_unit['scale_to_base'])
            extra = dict(source_metadata=source_metadata(source), row_lineage=deepcopy(result['row_lineage']),
                cell_lineage=deepcopy(result['cell_lineage']), binding=chosen,
                label=cat._metric(binding['metric_id'])['label'], query_ref={'tool':'stats_query','arguments':args},
                captures=[deepcopy(captures[r]) for r in sorted(records) if r in captures],
                citations=[{k:citations[e][k] for k in ('evidence_id','kind','publisher','title','edition',
                    'known_from','locator_summary','open_route')} for e in sorted(used)],
                manifest_handle=frozen.manifest_handle, evidence_manifest_sha=manifest['evidence_manifest_sha'],
                task_id=ctx['task_id'], pipeline_sha256=plan.sha256, presentation_version=2,
                pipeline_highlight=list(plan.highlight),
                pipeline_operation=plan.steps[step]['op'] if step is not None else None,
                answer_context=answer_policy()['context'] | {'country_geos':[g for g in geos if not reference.is_aggregate(g)]},
                native_handles=[item['handle'] for item in sources] if step is not None else [])
            extra['cell_metadata']=cell_metadata(source)
            if step is None:
                # A display must not gain decimals from later division/averaging.
                # The native decimal strings are the retained publisher precision.
                extra['display_decimals'] = min(1, min((max(0, -Decimal(row['cells'][source.value_field]['value']).as_tuple().exponent)
                    for row in source.table if row['cells'][source.value_field]['value'] is not None), default=1))
            if step is not None:
                if plan.steps[step]['op']=='rank':
                    rank_contexts[id(source)] = dict(population=sum(
                        row['cells']['rank']['value'] is not None for row in source.table))
                elif inputs and id(inputs[0]) in rank_contexts and any(c['name']=='rank' for c in source.columns):
                    rank_contexts[id(source)] = deepcopy(rank_contexts[id(inputs[0])])
                if id(source) in rank_contexts:
                    extra['rank_context'] = deepcopy(rank_contexts[id(source)])
                if plan.steps[step]['op'] == 'unit_scale':
                    input_column = next(c for c in inputs[0].columns if c['name'] == inputs[0].value_field)
                    output_column = next(c for c in source.columns if c['name'] == source.value_field)
                    shift = Decimal(output_column['scale_to_base']).adjusted() - Decimal(input_column['scale_to_base']).adjusted()
                    extra['display_decimals'] = min(12, max(0, descriptions[id(inputs[0])]['decimals'] + shift))
                extra['calculation'] = dict(step=step,pipeline_sha256=plan.sha256,operation=plan.steps[step]['op'],
                    parameters=deepcopy(plan.steps[step]),
                    output_shape=asdict(plan.step_shapes[step]),operands=[{
                        **{k:getattr(item,k) for k in ('metric_id','definition_id','publisher_id','binding_id','binding_version_id','dataset_id','frequency','value_field')},
                        'measure':deepcopy(descriptions[id(item)])}
                        for item in inputs])
            from railway_engine.runtime.loop.measures import measure
            extra['base_label'] = extra['label']
            descriptions[id(source)] = measure({'render_tables':extra})
            extra['label'] = descriptions[id(source)]['label']
            payload = dict(kind=kind, normalised_args=args if kind == 'stats_query' else
                {'pipeline_sha256':plan.sha256,'step':step}, source_time_basis='captured', engine_version='ask/2',
                status='success', output=result['table'], row_count=len(result['table']), columns=result['columns'],
                render_tables=extra, coverage=plan.coverage, warnings=[], catalog_refs=[],
                evidence_manifest_sha=manifest['evidence_manifest_sha'])
            saved = store.save_result(ctx | {'idempotency_key':f"{ctx['agent_run_id']}:ask:{plan.sha256}:{key}"},
                payload, project_lineage(result))
            _guard(db, ctx, expires_at, cancel)
            return deepcopy(result) | {'handle':saved['handle']}

        sources = [save(result, source, binding, 'stats_query', f'source:{i}')
                   for i,(result,source,binding) in enumerate(zip(answer['sources'],native,plan.sources))]
        references = [save(result, source, binding, 'stats_query', f'reference:{i}')
                      for i,(result,source,binding) in enumerate(zip(answer['references'],refs,plan.sources))]
        steps, current, step_sources = [], native[0], []
        for i,(step,result) in enumerate(zip(plan.steps,answer['steps'])):
            inputs=inputs_for(step,native,step_sources,refs,current)
            if step['op'] in ARITHMETIC_OPERATIONS:
                current=checked_arithmetic_source(plan,step,i,inputs,result)
            else:
                previous=inputs[0]
                current=previous.with_result(result,value_field='difference' if step['op']=='summary' else _columns_for(step,previous))
            current.grain=plan.step_shapes[i].grain
            step_sources.append(current)
            binding=next((s for s in plan.sources if s['binding_version_id']==current.binding_version_id),plan.sources[0])
            steps.append(save(result, current, binding, 'analysis', f'step:{i}', step=i, inputs=inputs))
            if step['op'] == 'summary':
                # Distinct immutable handles bind each claim to its displayed
                # measure. Values and lineage remain the checked summary cells.
                percentage = current.with_result(result, value_field='percent_change')
                steps[-1]['display_outputs'] = [deepcopy(steps[-1]),
                    save(result, percentage, binding, 'analysis', f'step:{i}:percent_change', step=i, inputs=inputs)]
        _guard(db, ctx, expires_at, cancel)
    answer = answer | dict(sources=sources, steps=steps, references=references)
    return StoredAnalysis(answer, sources, steps, references, answer['citations'])
