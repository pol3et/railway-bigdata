"""Typed arithmetic adapters for the existing compiler and frozen runtime ports."""
from dataclasses import replace
from copy import deepcopy
import json

from railway_engine.calculations.arithmetic import OPERATIONS, BINARY, facts_for_sources
from railway_engine.calculations.operation_shapes import SourceShape, infer_step
from railway_engine.catalogue.service import periods
from railway_engine.rules.facts import operand, cell, operation_facts as legacy_facts
from railway_engine.rules.types import Operation, Endpoint, FieldIssue


def frequency_issues(ask, sources=()):
    """Validate labels at their input frequency; roll_up.to is a frequency."""
    from railway_engine.catalogue import CatalogueError
    issues=[]
    for path,scope in [('',ask),*((f'/measures/{i}/scope',m['scope']) for i,m in enumerate(ask['measures']) if m.get('scope'))]:
        for key in ('from','to'):
            label=scope['period'].get(key)
            if label:
                try: periods(scope['frequency']['value'],label,label)
                except CatalogueError: issues.append(FieldIssue(path+'/period/'+key,'Period label does not match source frequency.'))
    native=tuple(s['frequency'] for s in sources) or (ask['frequency']['value'],)
    refs=native if ask.get('references') else ()
    states=[]; current=native[0]
    for i,step in enumerate(ask['steps']):
        try: frequency=inputs_for(step,native,states,refs,current)[0]
        except (ValueError,KeyError,IndexError): frequency=current
        keys=('from','to') if step['op'] in ('change.diff','change.pct','summary','cagr') else ('period',) if step['op']=='select_point' else ('base_period',) if step['op']=='rescale.index_base' else ()
        for key in keys:
            try: periods(frequency,step[key],step[key])
            except CatalogueError: issues.append(FieldIssue(f'/steps/{i}/{key}','Period label does not match source frequency.'))
        current='A' if step['op']=='roll_up' else frequency
        states.append(current)
    return tuple(issues)


def resolve_ref(ref, native, steps, references, current):
    from .compile import CompileError
    if ref is None: return current
    choices={'native':native,'step':steps,'reference':references}
    items=choices[ref['kind']]
    if ref['index']>=len(items): raise CompileError('STEP_TYPE: source reference is unavailable or forward')
    return items[ref['index']]


def inputs_for(step,native,steps,references,current):
    from .compile import CompileError
    if step['op'] in BINARY:
        return tuple(resolve_ref(step[side].get('source'),native,steps,references,current) for side in ('left','right'))
    inputs=(resolve_ref(step.get('input'),native,steps,references,current),)
    if step['op']=='append' and step['source']>=len(native):
        raise CompileError('STEP_TYPE: append source is unavailable')
    return inputs+(native[step['source']],) if step['op']=='append' else inputs


def source_shape(source,cat):
    from .native import native_semantics
    sem=native_semantics(cat,cat._binding(source['binding_id']))
    return SourceShape('series',source['frequency'],('geo',),('geo','period'),'value',json.dumps(sem,sort_keys=True),source['metric_id'],source['comparability_class'])


def compile_shapes(ask,sources,cat):
    from .compile import CompileError
    native=tuple(source_shape(s,cat) for s in sources)
    refs=native if ask.get('references') else ()
    shapes=[]; current=native[0]; used=set()
    native_dependencies=tuple(frozenset([i]) for i in range(len(sources)))
    dependencies=[]; current_dependencies=native_dependencies[0]
    native_axes=tuple(frozenset(periods(s['frequency'],s['period_from'],s['period_to'])) for s in sources)
    axes=[]; current_axis=native_axes[0]
    native_ranked=tuple(False for _ in sources)
    ranked=[]; current_ranked=False
    for i,step in enumerate(ask['steps']):
        inputs=inputs_for(step,native,shapes,refs,current)
        input_dependencies=inputs_for(step,native_dependencies,dependencies,native_dependencies if refs else (),current_dependencies)
        current_dependencies=frozenset().union(*input_dependencies)
        used.update(current_dependencies)
        input_axes=inputs_for(step,native_axes,axes,native_axes if refs else (),current_axis)
        input_ranked=inputs_for(step,native_ranked,ranked,native_ranked if refs else (),current_ranked)
        if step['op']=='aggregate' and step['across']=='geo' and len(input_axes[0]) != 1:
            raise CompileError('STEP_TYPE: country aggregate needs one period; select_point first')
        if step['op'] in BINARY:
            for side in ('left','right'):
                ref=step[side].get('source')
                allowed=({g['id'] for g in ask.get('references',[])} if ref and ref['kind']=='reference'
                         else set(sources[0]['geos']))
                if step[side]['geo'] is not None and step[side]['geo'] not in allowed:
                    raise CompileError('OPERAND_GEO_OUTSIDE_PROVED_SCOPE')
        current=infer_step(step,inputs)
        axis=frozenset().union(*input_axes)
        if step['op']=='append' and input_axes[0]&input_axes[1]:
            left_geos=(set(g['id'] for g in ask.get('references',[])) if step.get('input') and step['input']['kind']=='reference' else set(sources[0]['geos']))
            if left_geos & set(sources[step['source']]['geos']):
                raise CompileError('APPEND_OVERLAP')
        for key in (('from','to') if step['op'] in ('change.pct','change.diff','summary','cagr') else ('period',) if step['op']=='select_point' else ('base_period',) if step['op']=='rescale.index_base' else ()):
            if key in step and step[key] not in axis:
                raise CompileError('STEP_TYPE: endpoint is outside the input period scope')
        if 'from' in step and (step['from']==step['to'] or
                step['op']=='cagr' and step['from']>step['to']):
            raise CompileError('STEP_TYPE: endpoints must be distinct; CAGR endpoints must be ordered')
        if step['op']=='top_n' and not input_ranked[0]: raise CompileError('STEP_TYPE: top_n needs rank on its input branch')
        if step['op']=='select_point': axis=frozenset([step['period']])
        elif step['op'] in ('change.diff','change.pct','summary','cagr'): axis=frozenset([step['to']])
        elif step['op']=='roll_up': axis=frozenset(p[:4] for p in axis)
        current_axis=axis
        current_ranked=step['op']=='rank' or (step['op'] in ('filter','sort','top_n') and input_ranked[0])
        ranked.append(current_ranked)
        axes.append(axis); dependencies.append(current_dependencies)
        shapes.append(current)
    for output in ask['outputs']:
        if output['show']=='series':
            index=output.get('source')
            if index is not None and index>=len(native): raise CompileError('OUTPUT_SOURCE_UNAVAILABLE')
            used.update(range(len(native)) if index is None else [index])
    if refs: used.update(range(len(native)))
    if len(native)>1 and used!=set(range(len(native))): raise CompileError('UNUSED_SOURCE')
    return tuple(shapes)


def comparison_geos(ask,sources):
    """Follow geo provenance into comparisons; displayed references stay apart."""
    if not sources: return ()
    native=tuple(frozenset(s['geos']) for s in sources)
    refs=tuple(frozenset(g['id'] for g in ask.get('references',[])) for _ in sources) if ask.get('references') else ()
    states=[]; current=native[0]; compared=set()
    for step in ask['steps']:
        groups=inputs_for(step,native,states,refs,current)
        current=frozenset().union(*groups)
        if step['op'] in ('rank','summary') or (step['op']=='aggregate' and step['across']=='geo') or (step['op']=='sort' and step['field']=='value'):
            compared.update(current)
        if step['op']=='filter' and step['field']=='geo':
            values=set(step['values'])
            if step['cmp'] in ('eq','in'): current=current&values
            elif step['cmp']=='not_in': current=current-values
        if step['op']=='aggregate' or (step['op'] in BINARY and step['left']['geo'] is not None): current=frozenset()
        states.append(current)
    return tuple(sorted(compared))


def operation_facts(ask,sources,cat,reference=None,*,allowed_operations=()):
    if not sources: return legacy_facts(ask,sources,cat)
    if not any(s['op'] in OPERATIONS or s.get('input') for s in ask['steps']):
        return legacy_facts(ask,sources,cat)
    native=tuple((operand(cat,s),) for s in sources)
    refs=native if ask.get('references') else ()
    states=[]; current=native[0]; operations=[]; endpoints=[]
    from .compile import CompileError
    try: shapes=compile_shapes(ask,sources,cat)
    except CompileError: shapes=()
    preview=(_preview_sources(ask,sources,cat,reference) if
             all(s['op'] in allowed_operations and not (s['op']=='aggregate' and s['fn']=='sum' and s['across']=='geo') for s in ask['steps'])
             else None)
    for i,step in enumerate(ask['steps']):
        groups=inputs_for(step,native,states,refs,current)
        current=tuple(o for group in groups for o in group)
        operations.append(Operation(f'/steps/{i}',step['op'],current,step.get('fn'),step.get('across')))
        keys=('base_period',) if step['op']=='rescale.index_base' else ('from','to') if step['op'] in ('change.pct','change.diff','summary','cagr') else ()
        if preview is not None and keys:
            actual_native,actual_refs,_,actual_steps=preview
            previous=actual_steps[i-1] if i else actual_native[0]
            actual_input=inputs_for(step,actual_native,actual_steps[:i],actual_refs,previous)[0]
            for geo in sorted({r['values']['geo'] for r in actual_input.table if 'geo' in r['values']}):
                for key in keys:
                    row=next((r for r in actual_input.table if r['values'].get('geo')==geo and r['values'][actual_input.period_field]==step[key]),None)
                    state=row['cells'][actual_input.value_field] if row else {}
                    published=state.get('value') is not None
                    needs_nonzero=key=='base_period' or (key=='from' and step['op'] in ('change.pct','summary','cagr'))
                    from railway_engine.calculations.core import _decimal
                    endpoints.append(Endpoint(f'/steps/{i}/{key}',step['op'],current[0].source_id,geo,step[key],published,
                        bool(published and needs_nonzero and _decimal(state['value'])==0),
                        'partial' in state.get('cell_flags',()),state.get('missing_reason') or (None if published else 'not_observed')))
        for o in current:
            source=next(s for s in sources if s['id']==o.source_id)
            for geo in source['geos']:
                for key in keys:
                    if preview is not None: continue
                    state=cell(cat,source,geo,step[key])
                    state['zero'] &= key in ('from','base_period') and step['op'] in ('change.pct','summary','cagr','rescale.index_base')
                    endpoints.append(Endpoint(f'/steps/{i}/{key}',step['op'],o.source_id,geo,step[key],**state))
        if step['op'] in ('change.pct','cagr','share','ratio','rescale.index_base'):
            percent=step['op'] in ('change.pct','cagr','share')
            current=tuple(replace(o,unit_code='percent' if percent else 'index' if step['op']=='rescale.index_base' else 'ratio',
                                   unit_dimension='dimensionless',scale_to_base='0.01' if percent else '1') for o in current[:1])
        if step['op']=='roll_up': current=tuple(replace(o,frequency='A') for o in current)
        if shapes:
            shape=shapes[i]; semantics=shape.semantics
            current=tuple(replace(o,frequency=shape.frequency,unit_code=semantics['unit_code'],
                unit_dimension=semantics['unit_dimension'],scale_to_base=semantics['scale_to_base'],
                geo_rollup=semantics['geo_rollup'],definition=tuple(tuple(semantics[k]) if k=='additive_axes' else semantics[k]
                    for k in ('measure_kind','time_rollup','geo_rollup','additive_axes'))) for o in current)
            if step['op'] in (*BINARY,'aggregate'):
                current=(replace(current[0],metric_version_id=shape.metric_id,metric_id=shape.metric_id,
                                 comparability_class=shape.definition_id),)
        states.append(current)
    return tuple(operations),tuple(endpoints)


def _preview_sources(ask,sources,cat,reference):
    """Read transformed endpoint facts from the same bounded registry chain."""
    from types import SimpleNamespace
    from railway_engine.calculations import Executor, CalculationError
    from railway_engine.calculations.verify_arithmetic import VerificationEngine
    from .compile import CompileError,digest
    from .execute import execute_sources
    try:
        preview=SimpleNamespace(sha256=digest([ask,sources]),sources=sources,geos=tuple(sources[0]['geos']),
            reference_geos=tuple(g['id'] for g in ask.get('references',[])),steps=ask['steps'],
            period_to=sources[0]['period_to'],step_shapes=compile_shapes(ask,sources,cat),
            arithmetic_memberships=membership_data(reference,(*sources[0]['geos'],*(g['id'] for g in ask.get('references',[]))),sources[0]['period_to']) if reference else ())
        executor=Executor(None); executor._engine=VerificationEngine()
        return execute_sources(preview,cat.snapshot,executor)
    except (CompileError,CalculationError,ValueError,KeyError,ZeroDivisionError):
        return None


def origin_issues(ask,question,trusted_context):
    issues=[]
    for i,step in enumerate(ask['steps']):
        if step['op']!='filter': continue
        origin=step['origin']; kind,evidence=next(iter(origin.items()))
        valid=(question is not None and evidence in question) if kind=='heard' else evidence in trusted_context if kind=='context' else False
        if not valid: issues.append(FieldIssue(f'/steps/{i}/origin','Filter origin is not proved by trusted input.'))
    return tuple(issues)


def membership_data(reference,geos,period):
    memberships=[]
    for geo in geos:
        if reference.is_aggregate(geo):
            sets=reference.sets.get('sets',reference.sets.get('groups',[]))
            if isinstance(sets,dict): sets=[dict(v,id=k) for k,v in sets.items()]
            members=next((reference.members(s['id'],period) for s in sets if s.get('composition')==geo and s.get('mode')=='fixed'),())
            memberships.append((geo,tuple(members)))
    return tuple(memberships)


def arithmetic_facts(plan,inputs,step):
    aggregate_ids={geo for geo,_ in plan.arithmetic_memberships}
    expected=tuple(g for g in plan.geos if g not in aggregate_ids) if step['op']=='aggregate' else tuple(plan.geos)
    return facts_for_sources(step['op'],inputs,expected_geos=expected,memberships=plan.arithmetic_memberships)


def params_for(step,index):
    p={k:deepcopy(v) for k,v in step.items() if k not in ('op','input')}
    for side in ('left','right'):
        if side in p: p[side]={'geo':p[side]['geo']}
    return p|{'id':'ask:'+str(index)}


def output_coverage(plan,cat):
    """Use the checked registry on frozen inputs, without a database or prose.

    This numeric replay exists only for host coverage admission and result checks;
    published arithmetic is always executed by the PostgreSQL templates.
    """
    from railway_engine.calculations import Executor, CalculationError
    from railway_engine.calculations.verify_arithmetic import VerificationEngine
    from .execute import execute_sources
    executor=Executor(None); executor._engine=VerificationEngine()
    try:
        native,reference,_,steps=execute_sources(plan,cat.snapshot,executor)
    except (CalculationError,ValueError,KeyError,ZeroDivisionError):
        return dict(usable=False,output_cells=0,usable_output_cells=0,missing=[])
    selections=[]
    for i,output in enumerate(plan.outputs):
        chosen=(native if output.get('source') is None else [native[output['source']]]) if output['show']=='series' else [steps[output['step']]]
        selections.extend((f'/outputs/{i}',s) for s in chosen)
    selections.extend((f'/references/{i}',s) for i,s in enumerate(reference))
    count=observed=0; valid=True; missing=[]
    for path,source in selections:
        fields=('difference','percent_change') if any(s['op']=='summary' for s in plan.steps) and {'difference','percent_change'}<=set(c['name'] for c in source.columns) else (source.value_field,)
        usable=0
        for row in source.table:
            for field in fields:
                state=row['cells'][field]
                count+=1
                if state['value'] is not None: observed+=1; usable+=1
                else:
                    geo=row['values'].get('geo') or row['values'].get('scope') or row['values'].get('geo_left','')
                    missing.append(dict(path=path,geo=geo,period=row['values'][source.period_field],reason=state['missing_reason'] or 'unavailable input'))
        valid &= usable>0
    return dict(usable=valid,output_cells=count,usable_output_cells=observed,missing=missing)
