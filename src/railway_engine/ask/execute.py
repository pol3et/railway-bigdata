"""Code-only Pipeline execution, cell checks and cited presentation."""
from copy import deepcopy
from decimal import Decimal
from uuid import NAMESPACE_URL, uuid5

from railway_engine.calculations import CalculationError, Executor, Source
from railway_engine.calculations.contracts import validator
from railway_engine.calculations.core import (
    _CONTEXT_ROLES,
    _STATUS,
    _check_source,
    _lineage,
)
from railway_engine.catalogue import Catalogue
from railway_engine.catalogue.service import periods
from railway_engine.tools.evidence.service import column

from .compile import CompileError, digest
from .arithmetic import inputs_for, arithmetic_facts, params_for
from railway_engine.calculations.arithmetic import OPERATIONS as ARITHMETIC_OPERATIONS, run as run_arithmetic
from railway_engine.calculations.operation_shapes import calculations_sha256


def _native(plan, snapshot, binding, *, references=False):
    cat = Catalogue(snapshot)
    b = cat._binding(binding['binding_id']); sem = cat.semantics[b['semantics_id']]
    columns = [column('geo'), column('period','period'), column('value','decimal', **{k:sem[k] for k in
        ('measure_kind','unit_code','unit_dimension','scale_to_base','additive_axes','time_rollup','geo_rollup')}, adjustment='raw')]
    rows, lineage = [], {}
    observations = {(o['series_id'],o['period_key']):o for o in snapshot['observations']}
    for geo in plan.reference_geos if references else binding['geos']:
        matches = [s for s in cat._series(b) if s['dimensions'][b['dimension_map']['geo']] == geo]
        if len(matches) != 1: raise CompileError('RESULT_SCOPE: no unique native series')
        for period in periods(binding['frequency'], binding['period_from'], binding['period_to']):
            o = observations.get((matches[0]['id'],period))
            if o and o['has_value'] and ('value_num' not in o or o['value_num'] is None): raise CompileError('SNAPSHOT_VALUES_REQUIRED')
            rid = o['record_id'] if o else str(uuid5(NAMESPACE_URL, f'{plan.sha256}:{binding["id"]}:{geo}:{period}'))
            cell = {'value': o.get('value_num') if o else None, 'value_status': o.get('value_status') if o else None,
                'missing_reason': ((o or {}).get('missing_reason') or 'not_observed') if not o or not o['has_value'] else None,
                'missing_detail': None, 'flags': o.get('flags',[]) if o else [], 'cell_flags': o.get('cell_flags',[]) if o else []}
            rows.append({'row_id': rid,'values': {'geo': geo,'period': period,'value': cell['value']}, 'cells': {'value':cell},
                             'evidence_ids': [o['evidence_id']] if o else []})
            lineage[rid] = [{'record_id': rid,'role': 'value','step_id': None,'decision_id': None}] if o else []
    source = Source(rows,columns,lineage,('geo',),('geo','period'),'period','value', binding['metric_id'],binding['comparability_class'],binding['frequency'],
                    publisher_id=binding['publisher_id'],binding_version_id=binding['binding_version_id'],dataset_id=b['dataset_id'],binding_id=binding['binding_id'])
    source.cell_lineage = {r['row_id']:{'value':deepcopy(lineage[r['row_id']])} for r in rows}
    return source

def _result(source, *, diagnostics=()):
    from railway_engine.calculations.core import VERSION
    return {'table': deepcopy(source.table),'columns': deepcopy(source.columns),'row_lineage': deepcopy(source.row_lineage),
        'cell_lineage': deepcopy(source.cell_lineage),'diagnostics': list(diagnostics),'coverage': [],'durations_ms': {},'executor_version': VERSION}

def _change(executor, source, step, ident):
    field = 'percent_change' if step['op']=='change.pct' else 'difference'
    args = {'id': ident,'handle': 'pipeline','recipe': field,'left_row_id': None,'right_row_id': None,
                'from_period': step['from'],'to_period': step['to'],'base_period': None,'per': ['geo']}
    result = executor.execute_operation(step['op'],source,args)
    updated = source.with_result(result, value_field=field)
    present = {r['values']['geo'] for r in updated.table}
    # The historical analyze API returns refusals. A Pipeline must account for
    # every requested country, so materialize its refused change as a null cell.
    for geo in dict.fromkeys(r['values']['geo'] for r in source.table):
        if geo in present: continue
        endpoints = [r for r in source.table if r['values']['geo']==geo and r['values']['period'] in (step['from'],step['to'])]
        last = next((r for r in endpoints if r['values']['period']==step['to']), endpoints[-1])
        row = deepcopy(last)
        reasons = [r['values']['period']+': '+str(r['cells'][source.value_field]['missing_reason']) for r in endpoints if r['cells'][source.value_field]['value'] is None]
        missing = {'value': None,'value_status': None,'cell_flags': [],'missing_reason': 'not_observed' if reasons else 'undefined_calculation',
                       'missing_detail': '; '.join(reasons) or 'Change cannot be computed (zero base or incompatible endpoints).', 'flags': []}
        row['values'][field] = None; row['cells'][field] = missing
        row['evidence_ids'] = sorted({evidence for endpoint in endpoints for evidence in endpoint['evidence_ids']})
        updated.table.append(row)
        line = [item for r in endpoints for item in source.row_lineage[r['row_id']]]
        line += [dict(item,step_id=ident) for item in list(line)]
        updated.row_lineage[row['row_id']] = _lineage(line)
        updated.cell_lineage[row['row_id']] = deepcopy(source.cell_lineage.get(last['row_id'],{})) | {field:line}
    return updated, _result(updated,diagnostics=result['diagnostics'])

def execute_pipeline(plan, snapshot, connection):
    if digest(snapshot) != plan.snapshot_sha256: raise CompileError('SNAPSHOT_MISMATCH')
    if plan.calculations_sha256 != calculations_sha256(): raise CompileError('CALCULATIONS_MISMATCH')
    native,reference,outputs,step_sources=execute_sources(plan,snapshot,Executor(connection))
    citations = _citations(snapshot)
    claims, views = _present(plan, native, step_sources, reference, citations)
    answer={'status': _status(plan, [_result(s) for s in native]+outputs+[_result(s) for s in reference]),'pipeline_sha256': plan.sha256,
        'understood_as': plan.understood_as,'assumptions': list(plan.assumptions),'corrections': list(plan.corrections),
        'not_applied': list(plan.not_applied),'coverage': plan.coverage,'violations': list(plan.violations),
        'sources': [_result(s) for s in native],'steps': outputs,'references': [_result(s) for s in reference],
        'claims': claims,'citations': list(citations.values()),'views': views}
    used={e for result in answer['sources']+answer['steps']+answer['references'] for r in result['table'] for e in r['evidence_ids']}
    answer['citations']=[c for c in answer['citations'] if c['evidence_id'] in used]
    check_results(plan,answer,snapshot)
    return answer


def execute_sources(plan,snapshot,executor):
    """One source-composition path; the caller supplies the numeric engine."""
    native = [_native(plan,snapshot,s) for s in plan.sources]
    reference = [_native(plan,snapshot,s,references=True) for s in plan.sources] if plan.reference_geos else []
    current = native[0]
    outputs, step_sources = [], []
    for i, step in enumerate(plan.steps):
        op, ident = step['op'], 'ask:'+str(i)
        inputs=inputs_for(step,native,step_sources,reference,current)
        current=inputs[0]
        if op in ARITHMETIC_OPERATIONS:
            current,diagnostics=run_arithmetic(op,inputs,params_for(step,i),executor._engine,facts=arithmetic_facts(plan,inputs,step))
            result=_result(current,diagnostics=diagnostics)
        elif op in ('change.pct','change.diff'):
            current, result = _change(executor,current,step,ident)
        elif op in ('select_point','rank','top_n'):
            params = {k:v for k,v in step.items() if k not in ('op','input')} | {'id':ident}
            if op == 'top_n': params.update(field='rank',order='asc')
            result = executor.execute_operation(op,current,params)
            current = current.with_result(result)
        elif op == 'rescale.index_base':
            params = dict(id=ident,op='rescale',source_id='s1',field=current.value_field,method='index_base',basis='period',
                base_period=step['base_period'],base_item=None,order_by='period',per=['geo'],scale='100',enabled=True,**{'as':'indexed'})
            result=executor.execute_operation(op,current,params); current=current.with_result(result,value_field='indexed')
        elif op == 'append':
            params={'id': ident,'op': 'append','source_id': 's1','right_source': 's2','enabled': True,
                'require_same': ['metric_id','unit_id','frequency','definition_id','price_basis']}
            result=executor.execute_operation(op,[current,native[step['source']]],params); current=current.with_result(result)
        elif op == 'summary':
            # Summary is a table containing both registered endpoint operations.
            left, _ = _change(executor,current,step|{'op':'change.diff'},ident+':diff')
            right, _ = _change(executor,current,step|{'op':'change.pct'},ident+':pct')
            by_geo={r['values']['geo']:r for r in right.table}
            for row in left.table:
                r=by_geo[row['values']['geo']]; field='percent_change'
                row['values'][field]=r['values'][field]; row['cells'][field]=r['cells'][field]
                left.cell_lineage[row['row_id']][field]=right.cell_lineage[r['row_id']][field]
                left.row_lineage[row['row_id']]+=right.row_lineage[r['row_id']]
            left.columns += [c for c in right.columns if c['name']=='percent_change']
            current=left; result=_result(current)
        else: raise CompileError('OPERATION_UNAVAILABLE')
        current.grain=plan.step_shapes[i].grain
        outputs.append(result); step_sources.append(current)
    return native,reference,outputs,step_sources

def _citations(snapshot):
    captures = {capture['record_id']: capture for capture in snapshot.get('captures', [])}
    result = {}
    for row in snapshot['observations']:
        evidence = row.get('evidence_id')
        if not evidence:
            continue
        citation = {'evidence_id': evidence, 'record_id': row['record_id'], 'period': row['period_key'],
                        'open_route': '/api/evidence/'+evidence}
        capture = captures.get(row['record_id'])
        if capture is not None:
            if capture['evidence_id'] != evidence:
                raise CompileError('RESULT_CAPTURE_MISMATCH')
            citation.update(kind='table_cell',publisher=capture['publisher'],title=capture['title'],
                edition=capture['edition_id'],known_from=capture['known_from'].replace('+00:00','Z'),
                locator_summary=row['period_key'])
        result[evidence] = citation
    return result


def _status(plan, results):
    return 'partial' if plan.coverage['missing'] or any(
        cell['value'] is None for result in results for row in result['table'] for cell in row['cells'].values()
    ) else 'completed'


def _render(source, preset, ident, highlight, citations):
    from railway_engine.widgets.presets.compiler import _field, _hash, compile_view

    citation_fields = ('evidence_id','kind','publisher','title','edition','known_from','locator_summary','open_route')
    view_citations = {e: {k:c[k] for k in citation_fields} for e,c in citations.items()
                      if all(k in c for k in citation_fields)}
    cell_metadata={}
    if source.group_proofs:
        from railway_engine.calculations.core import _json, _digest
        from railway_engine.calculations.verify_arithmetic import rounded
        from fractions import Fraction
        for row in source.table:
            proof=source.group_proofs.get(_json({k:row['values'][k] for k in source.series_key}))
            if proof:
                period=row['values'][source.period_field]
                expected=set(proof['expected_member_ids'].get(period,()))
                observed=set(proof['observed_member_ids'].get(period,()))
                if expected:
                    cell_metadata[row['row_id']]={source.value_field:{'coverage':dict(
                        scope='group:'+_digest(proof)[:32],observed=len(observed),expected=len(expected),
                        fraction=rounded(Fraction(len(observed),len(expected))),weight_fraction=None,
                        missing_members=sorted(expected-observed),not_applicable_members=[],
                        observed_periods=1,expected_periods=1,method='count',floor='2/3')}}
    view = compile_view(preset,_result(source),source,widget_id=ident,version=1,citations=view_citations,
                        preserve_order=source.ordered,cell_metadata=cell_metadata)
    evidence_by_record = {c['record_id']: e for e,c in citations.items()}
    for row in view['render_tables']['main']:
        for field in row['cells']:
            edges = source.cell_lineage[row['row_id']][field]
            evidence = {evidence_by_record[item['record_id']] for item in edges if item['record_id'] in evidence_by_record}
            view['cells'][row['values']['_vw_cell_'+field]]['citations'] = [view_citations[e] for e in sorted(evidence) if e in view_citations]
    if highlight:
        for rows in view['render_tables'].values():
            for row in rows:
                row['values']['_vw_highlight'] = 'selected' if row['values'].get('geo') in highlight else 'other'
        for layer in view['view']['ir']['layers']:
            if layer['data'] in ('main','bands'):
                layer['encoding']['fill' if preset=='table' else 'color'] = _field(
                    '_vw_highlight', mapping={'selected':'#1d4ed8','other':'#94a3b8'})
    # Cell citations and visual highlights are part of the render identity.
    for rows in view['render_tables'].values():
        for row in rows:
            row['values'].pop('_vw_render_hash',None)
    view['render_hash'] = _hash({'view':view['view'],'tables':view['render_tables'],'cells':view['cells']})
    for rows in view['render_tables'].values():
        for row in rows:
            row['values']['_vw_render_hash'] = view['render_hash']
    validator('schema/view.schema.json').validate(view['view']['ir'])
    return view


def _present(plan, native, step_sources, reference, citations):
    claims, views = [], []
    selections = []
    for i, output in enumerate(plan.outputs):
        chosen = (native if output.get('source') is None else [native[output['source']]]) if output['show']=='series' else [step_sources[output['step']]]
        selections.extend((str(i), source, output['show']=='series', False, output.get('step')) for source in chosen)
    selections.extend(('reference:'+str(i),source,True,True,None) for i,source in enumerate(reference))
    for ident, source, series, is_reference, step_index in selections:
        field = source.value_field
        rank_population = None
        if step_index is not None:
            ranks = [i for i,step in enumerate(plan.steps[:step_index+1]) if step['op']=='rank']
            if ranks:
                rank_population = sum(row['cells']['rank']['value'] is not None for row in step_sources[ranks[-1]].table)
        for row in source.table:
            cell = row['cells'][field]; geo = row['values'].get('geo'); period = row['values']['period']
            label=geo or row['values'].get('scope') or row['values']['geo_left']+' minus '+row['values']['geo_right']
            unit = next(c['unit_code'] for c in source.columns if c['name']==field)
            value = cell['value'] if cell['value'] is not None else 'empty: '+(cell['missing_detail'] or cell['missing_reason'])
            rank = row['cells'].get('rank',{}).get('value')
            fields = [field] + (['rank'] if rank is not None and field != 'rank' else [])
            claims.append({'text': ('Reference — ' if is_reference else '')+f'{label}, {period}: {value} {unit}'+
                (f'; rank {rank} of {rank_population}' if rank is not None else '')+'.'+(' '+' '.join(source.caveats) if source.caveats else ''),
                'geo': geo, 'reference': is_reference, 'highlight': geo in plan.highlight,
                'value_refs': [{'row_id': row['row_id'],'column': name} for name in fields], 'evidence_ids': row['evidence_ids']})
        presets = ['line'] if series and plan.period_from != plan.period_to else ['bar','table']
        if source.series_key != ('geo',): presets=['table']
        for preset in presets:
            widget_id = str(uuid5(NAMESPACE_URL,plan.sha256+ident+preset+source.metric_id))
            try:
                view = _render(source,preset,widget_id,() if is_reference else plan.highlight,citations)
            except CalculationError as exc:
                # Preserve every country and cell when chart density exceeds
                # the renderer's capability; its canonical check chooses table.
                if exc.code != 'VIEW_INCOMPATIBLE' or 'table' not in exc.allowed_values:
                    raise
                if 'table' in presets:
                    continue
                widget_id = str(uuid5(NAMESPACE_URL,plan.sha256+ident+'table'+source.metric_id))
                view = _render(source,'table',widget_id,() if is_reference else plan.highlight,citations)
            view['reference'] = is_reference
            views.append(view)
    return claims, views


def _columns_for(step, current):
    if step['op'] in ARITHMETIC_OPERATIONS and step['op'] not in ('filter','sort'): return 'value'
    return ({'change.diff':'difference','change.pct':'percent_change','rescale.index_base':'indexed'}.get(step['op'])
            or current.value_field)


def _check_step_shape(step, previous, current, native):
    op = step['op']
    if op in ('select_point','rank','top_n'):
        params = {k:v for k,v in step.items() if k not in ('op','input')} | {'id':'check'}
        if op=='top_n': params.update(field='rank',order='asc')
        expected = Executor(None).execute_operation(op,previous,params)
        # Step IDs carry provenance, so compare its computed cells/ordering here;
        # the closed provenance guard below checks all actual lineage edges.
        if expected['table'] != current.table or expected['columns'] != current.columns:
            raise CompileError('RESULT_STEP_VALUE')
        return
    if op == 'append':
        if current.table != previous.table+native[step['source']].table:
            raise CompileError('RESULT_STEP_SHAPE')
        return
    expected_fields = ({'difference','percent_change'} if op=='summary' else {_columns_for(step,previous)})
    if {c['name'] for c in current.columns} != {c['name'] for c in previous.columns} | expected_fields:
        raise CompileError('RESULT_STEP_SHAPE')
    before = {r['row_id']:r for r in previous.table}
    if op == 'rescale.index_base':
        if set(before) != {r['row_id'] for r in current.table}:
            raise CompileError('RESULT_STEP_SHAPE')
    else:
        expected = {(r['values']['geo'],step['to']) for r in previous.table}
        actual = [(r['values']['geo'],r['values']['period']) for r in current.table]
        if len(actual) != len(expected) or set(actual) != expected:
            raise CompileError('RESULT_STEP_SHAPE')
    for row in current.table:
        original = before.get(row['row_id'])
        if original is None: raise CompileError('RESULT_STEP_SHAPE')
        for field,value in original['values'].items():
            if field not in expected_fields and row['values'].get(field) != value:
                raise CompileError('RESULT_STEP_VALUE')
        for field,value in original['cells'].items():
            if field not in expected_fields and row['cells'].get(field) != value:
                raise CompileError('RESULT_STEP_VALUE')
        if op in ('change.diff','change.pct','summary'):
            endpoints = {r['values']['period']:r['cells'][previous.value_field] for r in previous.table
                         if r['values']['geo']==row['values']['geo'] and r['values']['period'] in (step['from'],step['to'])}
            missing = len(endpoints)!=2 or any(cell['value'] is None for cell in endpoints.values())
            partial = any('partial' in cell['cell_flags'] for cell in endpoints.values())
            for field in expected_fields:
                zero_base = not missing and field=='percent_change' and Decimal(endpoints[step['from']]['value']).is_zero()
                if (row['cells'][field]['value'] is None) != (missing or partial or zero_base):
                    raise CompileError('RESULT_STEP_VALUE')


def check_results(plan, answer, snapshot):
    """Check the pinned native grid, every operation result, and rendered output."""
    if digest(snapshot) != plan.snapshot_sha256: raise CompileError('RESULT_SNAPSHOT_MISMATCH')
    if answer.get('pipeline_sha256') != plan.sha256: raise CompileError('RESULT_PIPELINE_MISMATCH')
    if (len(answer.get('sources',[])) != len(plan.sources) or len(answer.get('steps',[])) != len(plan.steps)
            or len(answer.get('references',[])) != (len(plan.sources) if plan.reference_geos else 0)):
        raise CompileError('RESULT_SCOPE')
    native = [_native(plan,snapshot,binding) for binding in plan.sources]
    reference = [_native(plan,snapshot,binding,references=True) for binding in plan.sources] if plan.reference_geos else []
    for expected,result in zip(native+reference,answer['sources']+answer['references']):
        if len(result['table']) != len(expected.table): raise CompileError('RESULT_SCOPE')
        if any(result.get(key) != _result(expected)[key] for key in ('table','columns','row_lineage','cell_lineage')):
            raise CompileError('RESULT_NATIVE_VALUE')
    citations = _citations(snapshot)
    used = {e for result in answer['sources']+answer['steps']+answer['references'] for row in result['table'] for e in row['evidence_ids']}
    if used - set(citations): raise CompileError('RESULT_CITATION')
    if answer['citations'] != [c for e,c in citations.items() if e in used]: raise CompileError('RESULT_CITATION')
    originals = {row['row_id']:row for source in native+reference for row in source.table}
    step_sources, current = [], native[0]
    try:
        for index,(step,result) in enumerate(zip(plan.steps,answer['steps'])):
            inputs=inputs_for(step,native,step_sources,reference,current)
            previous = inputs[0]
            if step['op'] in ARITHMETIC_OPERATIONS:
                current=checked_arithmetic_source(plan,step,index,inputs,result)
            else:
                current = previous.with_result(result,value_field='difference' if step['op']=='summary' else _columns_for(step,previous))
                _check_step_shape(step,previous,current,native)
            current.grain=plan.step_shapes[index].grain
            _check_source(current)
            for row in current.table:
                for field,cell in row['cells'].items():
                    edges = current.cell_lineage[row['row_id']][field]
                    if {edge['record_id'] for edge in edges} - set(originals): raise CompileError('RESULT_FOREIGN_LINEAGE')
                    cited = {citations[e]['record_id'] for e in row['evidence_ids']}
                    if {edge['record_id'] for edge in edges} - cited: raise CompileError('RESULT_CITATION')
                    if cell['value'] is not None and 'derived' in cell['cell_flags']:
                        inputs = [originals[edge['record_id']]['cells']['value'] for edge in edges
                                  if edge['role'] not in _CONTEXT_ROLES and originals[edge['record_id']]['cells']['value']['value'] is not None]
                        if not inputs or cell['value_status'] != max((item['value_status'] for item in inputs),key=_STATUS.index):
                            raise CompileError('RESULT_STATUS')
            step_sources.append(current)
    except CalculationError as exc:
        raise CompileError('RESULT_CONTRACT: '+exc.code) from exc
    results = answer['sources']+answer['steps']+answer['references']
    if answer['status'] != _status(plan,results): raise CompileError('RESULT_STATUS')
    if (answer['understood_as'] != plan.understood_as or answer['coverage'] != plan.coverage
            or answer['assumptions'] != list(plan.assumptions) or answer['corrections'] != list(plan.corrections)
            or answer['not_applied'] != list(plan.not_applied) or answer['violations'] != list(plan.violations)):
        raise CompileError('RESULT_PLAN_METADATA')
    claims, views = _present(plan,native,step_sources,reference,citations)
    if answer['claims'] != claims or answer['views'] != views: raise CompileError('RESULT_PRESENTATION')
    return True


def checked_arithmetic_source(plan,step,index,inputs,result):
    from railway_engine.calculations.verify_arithmetic import VerificationEngine
    expected,diagnostics=run_arithmetic(step['op'],inputs,params_for(step,index),VerificationEngine(),facts=arithmetic_facts(plan,inputs,step))
    wanted=_result(expected,diagnostics=diagnostics)
    if any(result.get(k)!=wanted[k] for k in ('table','columns','row_lineage','cell_lineage','diagnostics','coverage')):
        raise CompileError('RESULT_ARITHMETIC_VALUE_OR_LINEAGE')
    return expected
