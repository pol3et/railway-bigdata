"""Structural done-check for model-declared requested outputs. No prose parsing.

Requirements describe what was asked, independently of the proposed execution.
The planner must retain them during repair. Saved legacy Asks may lack them.
"""
from .compile import CompileError


def check_requested(ask, *, required=False, pipeline=None):
    requirements = ask.get('requested')
    if not requirements:
        if required:
            raise CompileError('REQUEST_COVERAGE: declare every requested operation, scope and unit in requested')
        return True
    steps = ask['steps']

    def branch(index, seen=()):
        if index in seen or not 0 <= index < len(steps):
            return [], set()
        step = steps[index]
        refs = [step[side].get('source') for side in ('left','right')] if step['op'] in ('geo_difference','ratio','share') else [step.get('input')]
        chain, sources = [step], set()
        for ref in refs:
            if ref is None:
                ref = dict(kind='step', index=index-1) if index else dict(kind='native', index=0)
            if ref['kind'] == 'step':
                previous, native = branch(ref['index'], (*seen,index))
                chain.extend(previous); sources.update(native)
            else:
                sources.add(ref['index'])
        if step['op']=='append': sources.add(step['source'])
        return chain, sources

    outputs = []
    for output in ask['outputs']:
        if output['show']=='series':
            for source in range(len(ask['measures'])) if output.get('source') is None else [output['source']]:
                outputs.append(([], {source}, None))
        else:
            chain, sources = branch(output['step'])
            outputs.append((chain, sources, output['step']))
    geos = set(pipeline.geos if pipeline else (g['id'] for g in ask['geos']))
    references = {g['id'] for g in ask.get('references', [])}
    failures = []
    def filtered(values, step):
        import operator
        wanted=step['values']; cmp=step['cmp']
        if cmp=='in': return values & set(wanted)
        if cmp=='not_in': return values - set(wanted)
        compare={'eq':operator.eq,'lt':operator.lt,'lte':operator.le,'gt':operator.gt,'gte':operator.ge}[cmp]
        return {v for v in values if compare(v,wanted[0])}

    for index, req in enumerate(requirements):
        source = req['source']
        scope = (ask['measures'][source].get('scope') or ask) if source < len(ask['measures']) else None
        covered = False
        for chain, sources, output_index in outputs:
            if scope is None or source not in sources or not set(req['geos']) <= geos or not set(req['references']) <= references:
                continue
            if req['frequency'] is not None and scope['frequency']['value'] != req['frequency']:
                continue
            if req['operation']=='series':
                matches = [{}] if not chain else []
            else:
                matches = [s for s in chain if s['op']==req['operation']]
            for match in matches:
                if any(req[k] is not None and match.get(k) != req[k] for k in ('fn','across','order','n')):
                    continue
                if req['input_operation'] is not None and not any(s['op']==req['input_operation'] for s in chain[1:]):
                    continue
                from railway_engine.catalogue.service import periods as period_axis
                axis=None
                if scope['period'].get('from') and scope['period'].get('to'):
                    try: axis=set(period_axis(scope['frequency']['value'],scope['period']['from'],scope['period']['to']))
                    except ValueError: axis=set()
                selected_geos=set(geos)
                for step in reversed(chain):
                    if step['op']=='filter' and step['field']=='geo': selected_geos=filtered(selected_geos,step)
                for step in reversed(chain):
                    if step is match: break
                    if step['op']=='filter' and step['field']=='period' and axis is not None: axis=filtered(axis,step)
                    if step['op']=='select_point' and axis is not None: axis &= {step['period']}
                    if step['op']=='append' and axis is not None and step['source'] < len(ask['measures']):
                        other=ask['measures'][step['source']].get('scope') or ask
                        if other['period'].get('from') and other['period'].get('to'):
                            axis.update(period_axis(other['frequency']['value'],other['period']['from'],other['period']['to']))
                if not set(req['geos']) <= selected_geos: continue
                if (req['start'] and req['end'] and axis is not None
                        and (req['operation'] in ('series','unit_scale') or
                             req['operation']=='aggregate' and req['across']=='time')):
                    try: expected=set(period_axis(scope['frequency']['value'],req['start'],req['end']))
                    except ValueError: continue
                    if axis != expected: continue
                bounds = next((s for s in chain if s['op'] in ('change.pct','change.diff','cagr','summary')),
                              {'from':min(axis),'to':max(axis)} if axis else scope['period'])
                if axis == set() or any(req[k] is not None and bounds.get(v) != req[k] for k,v in (('start','from'),('end','to'))):
                    continue
                if req['unit'] is not None:
                    if pipeline:
                        unit=(pipeline.step_shapes[output_index].semantics['unit_code'] if output_index is not None
                              else pipeline.sources[source]['unit_code'])
                    else:
                        unit=next((s.get('unit') for s in chain if s['op']=='unit_scale'),None)
                    # Native units are bound by the compiler, never guessed.
                    if (pipeline or unit is not None) and unit != req['unit']: continue
                covered = True
                break
            if covered: break
        if not covered:
            failures.append(f"requested[{index}] {req['operation']} scope/unit/output is absent")
    if failures:
        raise CompileError('REQUEST_COVERAGE: '+'; '.join(failures))
    return True
