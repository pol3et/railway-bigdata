"""Structural done-check for model-declared requested outputs. No prose parsing.

Requirements describe what was asked, independently of the proposed execution.
The planner must retain them during repair. Saved legacy Asks may lack them.
"""
from .compile import CompileError


# A published endpoint summary exposes both registered calculations. These
# relationships concern typed outputs, never words in a user's question.
SUMMARY_CHANGES = {'change.diff': 'difference', 'change.pct': 'percent_change'}


def available_operations():
    from .wire import SUPPORTED_OPERATIONS
    return ('series', *SUPPORTED_OPERATIONS)


class RequestCoverageError(CompileError):
    """Internal repair facts and host-owned disclosure have separate channels."""
    def __init__(self, missing, *, declaration=False, available=None, missing_operations=()):
        operations = tuple(available or available_operations())
        self.feedback = dict(missing=missing, available_operations=list(operations),
                             declaration_invalid=declaration, missing_operations=list(missing_operations))
        labels = {'series':'observed values', 'select_point':'values for the selected period',
                  'rank':'ranking', 'top_n':'top countries', 'change.pct':'percentage change',
                  'change.diff':'difference', 'summary':'endpoint changes', 'aggregate':'aggregate statistic',
                  'cagr':'compound growth rate', 'window':'trailing statistic', 'filter':'filtered values',
                  'sort':'ordered values', 'unit_scale':'unit conversion', 'roll_up':'quarterly total',
                  'ratio':'ratio', 'share':'share', 'geo_difference':'country difference',
                  'rescale.index_base':'index', 'append':'combined series'}
        unsupported = any(r['operation'] not in operations for r in missing)
        self.unsupported = unsupported
        if unsupported:
            self.user_message = 'The requested operation is not supported. I can show observed values or calculate supported comparisons instead.'
        else:
            names = ', '.join(dict.fromkeys(labels[r['operation']] for r in missing))
            self.user_message = ('I could not validate the requested '+names+'. '
                                 'I can show the checked observed values; the requested calculation remains unapplied.')
        super().__init__('REQUEST_COVERAGE: '+'; '.join(
            f"requested[{r['index']}] {r['operation']} scope/unit/output is absent" for r in missing))


def check_declaration(ask, unit_codes, *, available=None):
    """Validate codes before retaining intent; never interpret a prose alias."""
    operations = tuple(available or available_operations())
    invalid = []
    for i, req in enumerate(ask.get('requested') or []):
        fields = invalid_declaration_fields(req, unit_codes, operations)
        if fields: invalid.append(dict(req,index=i,invalid_fields=fields))
    if invalid:
        error = RequestCoverageError(invalid,declaration=True,available=operations)
        error.feedback['unit_codes'] = sorted(unit_codes)
        raise error


def invalid_declaration_fields(req, unit_codes, operations):
    domains = dict(operation=operations, input_operation=(None,*operations), unit=(None,*unit_codes),
                   fn=(None,'count','min','max','sum','mean','median'), across=(None,'time','geo'),
                   order=(None,'asc','desc'))
    if req['operation'] in ('change.pct','cagr'):
        domains['unit']=tuple(unit for unit in domains['unit'] if unit in (None,'percent'))
    return [key for key, values in domains.items() if req[key] not in values]


def retain_requested(previous, proposed, unit_codes):
    """Only invalid declaration fields may change; every valid obligation survives."""
    from copy import deepcopy
    retained = deepcopy(previous)
    for i, req in enumerate(retained):
        if i >= len(proposed): continue
        # A known but disabled operation is still a valid obligation. Its
        # absence from this skill must never authorize replacing it with series.
        # A repaired operation can expose an incompatible output unit. Recheck
        # each field after preceding code repairs, retaining scope throughout.
        for key in ('operation','input_operation','unit','fn','across','order'):
            if key not in invalid_declaration_fields(req,unit_codes,available_operations()): continue
            if key=='unit' and proposed[i][key] is None: continue
            req[key] = proposed[i][key]
    return retained


def bind_declared_endpoint_siblings(ask):
    """Normalize only an unambiguous, structurally impossible implicit chain.

    The selected outputs and independently declared obligations are unchanged.
    No user prose is interpreted and no new metric, period or operation is added.
    Explicit step/input references and incompatible requests are never rewritten.
    The result still goes through the complete compiler and evidence checks.
    """
    from copy import deepcopy
    value = deepcopy(ask)
    steps = value.get('steps', [])
    requests = value.get('requested') or []
    operations = {'change.diff', 'change.pct'}
    def declared(step):
        return {r['source'] for r in requests
                if r['operation'] == step['op']
                and r.get('input_operation') in (None, 'series')
                and r.get('start') in (None, step['from'])
                and r.get('end') in (None, step['to'])}
    for i in range(1, len(steps)):
        previous, current = steps[i-1], steps[i]
        if (previous['op'] not in operations or current['op'] not in operations
                or previous['op'] == current['op'] or current.get('input') is not None
                or (previous['from'], previous['to']) != (current['from'], current['to'])):
            continue
        prior_ref = previous.get('input')
        if prior_ref is None:
            if i != 1: continue
            prior_ref = {'kind': 'native', 'index': 0}
        if prior_ref.get('kind') != 'native': continue
        source = prior_ref.get('index')
        if (type(source) is not int or not 0 <= source < len(value.get('measures', []))
                or declared(previous) != {source} or declared(current) != {source}):
            continue
        current['input'] = {'kind': 'native', 'index': source}
    return value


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
            requested_geos = set(req['geos'])
            group = (ask.get('geo_set') or {}).get('id')
            if group and group in requested_geos:
                requested_geos.remove(group)
                requested_geos.update(geos)
            # An empty declaration inherits the plan's selections, including
            # explicit filters; only named countries/groups constrain them.
            if scope is None or source not in sources or not requested_geos <= geos or not set(req['references']) <= references:
                continue
            if req['frequency'] is not None and scope['frequency']['value'] != req['frequency']:
                continue
            selections = ('select_point','filter','sort')
            if req['operation'] in ('series','select_point'):
                matches = [{}] if all(s['op'] in selections for s in chain) else []
            else:
                matches = [s for i,s in enumerate(chain) if s['op']==req['operation'] or
                           (s['op']=='summary' and req['operation'] in SUMMARY_CHANGES
                            and all(after['op'] in selections for after in chain[:i]))]
            for match in matches:
                upstream = chain[chain.index(match)+1:] if match else chain
                parameters = dict(match)
                if req['operation'] in ('rank','top_n') or match.get('by')=='geo' or match.get('op')=='summary':
                    parameters['across'] = 'geo'
                if req['operation']=='window': parameters['across']='time'
                if req['operation']=='top_n':
                    parameters['order']=next((s.get('order','desc') for s in upstream if s['op']=='rank'),None)
                if any(req[k] is not None and parameters.get(k) != req[k] for k in ('fn','across','order','n')):
                    continue
                input_op = req['input_operation']
                native_input = input_op=='series' and all(s['op'] in selections for s in upstream)
                if input_op is not None and not native_input and not any(s['op']==input_op for s in upstream):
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
                if not requested_geos <= selected_geos: continue
                if req['operation']=='select_point' and axis is not None and len(axis)!=1: continue
                if (req['start'] and req['end'] and axis is not None
                        and (req['operation'] in ('series','select_point','unit_scale') or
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
                    units = {unit}
                    # Summary exposes both difference (native unit) and
                    # percent_change. Check the specific requested output;
                    # its primary shape describes only the native difference.
                    if match.get('op')=='summary':
                        if req['operation']=='change.pct':
                            unit='percent'; units={unit}
                        elif req['operation']=='summary':
                            units.add('percent')
                    if (pipeline or unit is not None) and req['unit'] not in units: continue
                covered = True
                break
            if covered: break
        if not covered:
            failures.append(dict(req,index=index))
    if failures:
        delivered = {s['op'] for chain,_,_ in outputs for s in chain}
        if any(not chain or all(s['op'] in ('select_point','filter','sort') for s in chain) for chain,_,_ in outputs):
            delivered.add('series')
        missing_operations = list(dict.fromkeys(op for req in failures
            for op in (req['operation'],req['input_operation']) if op is not None and op not in delivered))
        raise RequestCoverageError(failures,missing_operations=missing_operations)
    return True
