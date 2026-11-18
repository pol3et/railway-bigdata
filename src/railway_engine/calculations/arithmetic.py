"""Bounded typed arithmetic. Questions and model-authored numbers never enter here."""
from copy import deepcopy
from dataclasses import dataclass, replace
import operator
import json
from pathlib import Path

from railway_engine.rules import evaluate, load_registry
from railway_engine.rules.types import Operand, Operation, RuleContext
from railway_engine.tools.evidence.service import column
from .core import (_check_source, _column, _decimal, _derived_cell, _diagnostic,
                   _digest, _json, _lineage, _period_number, _role, _PERIOD, _cell_inputs)
from .errors import CalculationError

OPERATIONS = ('geo_difference', 'ratio', 'share', 'cagr', 'window', 'roll_up',
              'filter', 'sort', 'aggregate', 'unit_scale')
BINARY = ('geo_difference', 'ratio', 'share')
CAVEATS_PATH = Path(__file__).resolve().parents[3] / 'config/calculations/caveats.json'
CAVEATS = json.loads(CAVEATS_PATH.read_text())
if set(CAVEATS) != {'schema_version','roll_up','aggregate','median'} or CAVEATS.pop('schema_version') != 'arithmetic-caveats/1' or any(not isinstance(v,str) or not v for v in CAVEATS.values()):
    raise ValueError('Invalid pinned arithmetic caveats')


@dataclass(frozen=True)
class ArithmeticFacts:
    operands: tuple[Operand, ...]
    expected_geos: tuple[str, ...] = ()
    memberships: tuple[tuple[str, tuple[str, ...]], ...] = ()


def _operand(source, index):
    sem = _column(source, source.value_field)
    if not all((source.publisher_id, source.binding_version_id, source.dataset_id)):
        raise CalculationError('DEFINITION_DIFFERS', 'Trusted publisher, binding and dataset identities are required.')
    return Operand('/sources/'+str(index), str(index), source.metric_id, source.publisher_id,
                   source.definition_id, source.frequency, sem['unit_code'], sem['unit_dimension'],
                   sem['scale_to_base'], sem['geo_rollup'],
                   tuple(tuple(sem[k]) if k == 'additive_axes' else sem[k]
                         for k in ('measure_kind','time_rollup','geo_rollup','additive_axes')),
                   source.binding_id or source.binding_version_id, source.metric_id, source.dataset_id)


def facts_for_sources(op, inputs, *, expected_geos=(), memberships=()):
    """Host adapter; callers obtain geography membership from the frozen reference."""
    return ArithmeticFacts(tuple(_operand(s,i) for i,s in enumerate(inputs)),
                           tuple(expected_geos), tuple(memberships))


def _guard(op, inputs, params, facts):
    if not isinstance(params,dict):
        raise CalculationError('INVALID_ARGUMENT','Operation parameters must be an object.')
    if len(inputs) != (2 if op in BINARY else 1):
        raise CalculationError('INVALID_ARGUMENT', 'Wrong number of arithmetic inputs.')
    if not isinstance(facts, ArithmeticFacts) or facts.operands != tuple(_operand(s,i) for i,s in enumerate(inputs)):
        raise CalculationError('DEFINITION_DIFFERS', 'Operation facts do not match the resolved inputs.')
    if any(len(s.table) > 10000 for s in inputs):
        raise CalculationError('ROW_LIMIT_EXCEEDED', 'Arithmetic is bounded to 10,000 input cells.')
    if op not in ('filter','sort'):
        for source in inputs:
            if source.series_key!=('geo',):
                raise CalculationError('INVALID_ARGUMENT','Arithmetic inputs require one country series key.')
            keys=[(r['values']['geo'],r['values'][source.period_field]) for r in source.table]
            if len(keys)!=len(set(keys)):
                raise CalculationError('DUPLICATE_KEYS','Arithmetic alignment keys must be unique.')
    allowed = {
        'geo_difference': {'left','right'}, 'ratio': {'left','right'}, 'share': {'left','right'},
        'cagr': {'from','to','by','basis'}, 'window': {'fn','size','missing'},
        'roll_up': {'to','fn','missing'}, 'filter': {'field','cmp','values','origin'},
        'sort': {'field','order'}, 'aggregate': {'fn','across','missing'}, 'unit_scale': {'unit'},
    }[op]
    required = allowed - ({'missing'} if op == 'aggregate' else set())
    if set(params) - allowed - {'id'} or not required <= set(params) or not isinstance(params.get('id'),str) or not 1 <= len(params['id']) <= 120:
        raise CalculationError('INVALID_ARGUMENT', 'Closed, complete operation parameters are required.')
    geos = tuple(sorted({r['values'].get('geo') for s in inputs for r in s.table if 'geo' in r['values']}))
    aggregates = tuple(g for g,_ in facts.memberships)
    context = RuleContext(operations=(Operation('/operation',op,facts.operands,params.get('fn'),params.get('across')),),
                          allowed_operations=OPERATIONS, geos=geos, aggregate_geos=aggregates,
                          compares_countries=(op == 'aggregate' and params['across']=='geo') or (op=='sort' and params['field']=='value'), ratio_pairs=load_registry().ratio_pairs)
    blocked = [v for v in evaluate(context) if v.severity == 'block']
    if blocked:
        raise CalculationError(blocked[0].rule, blocked[0].user_sentence)
    if op in BINARY:
        for side in ('left','right'):
            p=params[side]
            if not isinstance(p,dict) or set(p) != {'geo'} or (p['geo'] is not None and (not isinstance(p['geo'],str) or not p['geo'])):
                raise CalculationError('INVALID_ARGUMENT', 'A resolved operand requires a nullable geo.')
        left,right=params['left']['geo'],params['right']['geo']
        if op == 'geo_difference' and (not left or not right or left == right or left in aggregates or right in aggregates):
            raise CalculationError('INVALID_ARGUMENT', 'A country gap requires two distinct country IDs.')
        if (left is None) != (right is None):
            raise CalculationError('INVALID_ARGUMENT', 'Align both operands by geography, or name both countries.')
        if op in ('geo_difference','share') and inputs[0].binding_version_id != inputs[1].binding_version_id:
            raise CalculationError('DEFINITION_DIFFERS', 'This operation requires the same published binding.')
        if op == 'share' and (not left or right not in dict(facts.memberships) or left not in dict(facts.memberships)[right]):
            raise CalculationError('P-GEO-1', 'Share requires a proved member and its publisher aggregate.')
    if op == 'cagr':
        if params['by'] != 'geo' or params['basis'] not in ('year','period'):
            raise CalculationError('INVALID_ARGUMENT','Choose year or native-period CAGR.')
        for p in (params['from'],params['to']):
            if not isinstance(p,str) or not _PERIOD[inputs[0].frequency].fullmatch(p):
                raise CalculationError('INVALID_ARGUMENT','CAGR endpoints must match source frequency.')
        if params['from'] >= params['to']:
            raise CalculationError('INVALID_ARGUMENT','CAGR needs ordered distinct endpoints.')
    if op == 'window' and (params['fn'] not in ('mean','sum') or type(params['size']) is not int or not 1<=params['size']<=100 or params['missing'] != 'complete'):
        raise CalculationError('INVALID_ARGUMENT','Window requires a complete bounded mean or sum.')
    if op=='window' and params['fn']=='sum':
        sem=_column(inputs[0],inputs[0].value_field)
        if sem['measure_kind']!='flow' or sem['time_rollup']!='sum':
            raise CalculationError('INVALID_ARGUMENT','A summed window requires an additive flow measure.')
    if op == 'roll_up':
        sem=_column(inputs[0],inputs[0].value_field)
        if params != {'id':params['id'],'to':'A','fn':'sum','missing':'complete'} or inputs[0].frequency != 'Q' or sem['measure_kind'] != 'flow' or sem['time_rollup'] != 'sum':
            raise CalculationError('INVALID_ARGUMENT','Only four-quarter additive flow roll-up is supported.')
    if op == 'aggregate':
        if params['across']=='time':
            sem=_column(inputs[0],inputs[0].value_field)
            if params['fn'] not in ('sum','mean','median','min','max','count') or params.get('missing') not in ('available','complete'):
                raise CalculationError('INVALID_ARGUMENT','Time statistic requires a supported function and missing-value policy.')
            if params['fn']=='sum' and (params['missing']!='complete' or sem['measure_kind']!='flow' or sem['time_rollup']!='sum'):
                raise CalculationError('INVALID_ARGUMENT','Time sums require complete additive flow observations.')
            return
        if params['fn'] not in ('median','mean','min','max','count') or params['across'] != 'geo' or params.get('missing','available') != 'available':
            raise CalculationError('P-GEO-1','Country sums are unavailable; choose a published aggregate or country statistic.')
        if len({r['values'][inputs[0].period_field] for r in inputs[0].table}) > 1:
            raise CalculationError('INVALID_ARGUMENT','Country statistics require one period.')
        if not facts.expected_geos or len(set(facts.expected_geos)) != len(facts.expected_geos) or not set(geos) <= set(facts.expected_geos):
            raise CalculationError('INVALID_ARGUMENT','Statistic requires frozen expected country membership.')
    if op=='unit_scale':
        from .unit_scales import target
        target(_column(inputs[0],inputs[0].value_field),params['unit'])


def _missing(reason, detail):
    return dict(value=None,value_status=None,cell_flags=[],missing_reason=reason,missing_detail=detail[:2000],flags=[])


def _selected(source, geo):
    return {((r['values'].get('geo') if geo is None else geo),r['values'][source.period_field]):r
            for r in source.table if geo is None or r['values'].get('geo') == geo}


def _jobs(op, inputs, p, facts):
    """Declared output dimensions and complete dependency sets, including holes."""
    s=inputs[0]
    jobs=[]
    if op in BINARY:
        a,b=(_selected(src,p[side]['geo']) for src,side in zip(inputs,('left','right')))
        named=p['left']['geo'] is not None
        keys=sorted({k[1] for k in a}|{k[1] for k in b}) if named else sorted(set(a)|set(b))
        for key in keys:
            period=key if named else key[1]
            ka=(p['left']['geo'],period) if named else key
            kb=(p['right']['geo'],period) if named else key
            dims=({'geo_left':ka[0],'geo_right':kb[0]} if named else {'geo':key[0]})|{'period':period}
            jobs.append((dims,[(0,a.get(ka),'value'),(1,b.get(kb),'base' if op=='geo_difference' else 'denominator')],2))
    elif op == 'unit_scale':
        jobs=[({k:r['values'][k] for k in (*s.series_key,s.period_field)},[(0,r,'value')],1) for r in s.table]
    elif op == 'aggregate' and p['across']=='geo':
        if s.table:
            period=s.table[0]['values'][s.period_field]
            by_geo={r['values']['geo']:r for r in s.table}
            scope='Reporting countries: '+', '.join(sorted(facts.expected_geos))
            jobs.append(({'scope':scope,'period':period},[(0,by_geo.get(g),'member') for g in sorted(facts.expected_geos)],len(facts.expected_geos)))
    else:
        groups={}
        for row in s.table: groups.setdefault(row['values']['geo'],{})[row['values'][s.period_field]]=row
        for geo,rows in sorted(groups.items()):
            if op == 'aggregate':
                from railway_engine.catalogue.service import periods
                axis=periods(s.frequency,min(rows),max(rows))
                jobs.append(({'geo':geo,'period':max(rows)},[(0,rows.get(period),'member') for period in axis],len(axis)))
            elif op == 'cagr':
                context=[(0,r,'selection_context') for period,r in sorted(rows.items()) if p['from']<period<p['to']]
                jobs.append(({'geo':geo,'period':p['to']},[(0,rows.get(p['from']),'base'),(0,rows.get(p['to']),'value')]+context,2))
            elif op == 'roll_up':
                for year in sorted({k[:4] for k in rows}):
                    jobs.append(({'geo':geo,'period':year},[(0,rows.get(year+'-Q'+str(q)),'member') for q in range(1,5)],4))
            elif op == 'window':
                numbered={_period_number(k,s.frequency):r for k,r in rows.items()}
                for period in sorted(rows):
                    end=_period_number(period,s.frequency)
                    jobs.append(({'geo':geo,'period':period},[(0,numbered.get(n),'member') for n in range(end-p['size']+1,end+1)],p['size']))
    return jobs


def _subset(op, source, p):
    from .cross_section import _subset as subset
    field=source.value_field if p['field']=='value' else p['field']
    if p['field'] not in ('geo','period','value') or field not in {c['name'] for c in source.columns}:
        raise CalculationError('INVALID_ARGUMENT','Filter/sort field is unavailable.')
    def val(row):
        v=row['values'][field]
        return _decimal(v) if p['field']=='value' and v is not None else v
    if op == 'sort':
        if p['order'] not in ('asc','desc'): raise CalculationError('INVALID_ARGUMENT','Unknown sort order.')
        rows=sorted(source.table,key=lambda r:tuple(str(r['values'][k]) for k in source.row_key))
        present=[r for r in rows if val(r) is not None]
        present.sort(key=val,reverse=p['order']=='desc')
        result=subset(source,present+[r for r in rows if val(r) is None])
        result.ordered=True
        return result,[]
    values=p['values']
    if not isinstance(values,list) or not 1<=len(values)<=40 or any(not isinstance(v,str) for v in values) or len(set(values))!=len(values):
        raise CalculationError('INVALID_ARGUMENT','Filter values must be unique bounded strings.')
    cmp=p['cmp']
    if cmp not in ('in','not_in','eq','lt','lte','gt','gte') or (cmp not in ('in','not_in') and len(values)!=1):
        raise CalculationError('INVALID_ARGUMENT','Invalid filter comparison.')
    if p['field']=='period' and any(not _PERIOD[source.frequency].fullmatch(v) for v in values):
        raise CalculationError('INVALID_ARGUMENT','Filter period differs from source frequency.')
    values=[_decimal(v) for v in values] if p['field']=='value' else values
    if len(set(values))!=len(values):
        raise CalculationError('INVALID_ARGUMENT','Filter thresholds must be distinct values.')
    comparison={'eq':operator.eq,'lt':operator.lt,'lte':operator.le,'gt':operator.gt,'gte':operator.ge}.get(cmp)
    def keep(row):
        v=val(row)
        return v is not None and (v in values if cmp=='in' else v not in values if cmp=='not_in' else comparison(v,values[0]))
    rows=[r for r in source.table if keep(r)]
    excluded=[r['row_id'] for r in source.table if not keep(r)]
    return subset(source,rows),[_diagnostic('FILTERED_ROWS','Excluded rows do not match the explicit filter, including missing values.',p['id'],excluded)]


def run(op, inputs, params, engine, *, facts=None):
    for s in inputs: _check_source(s)
    inputs=tuple(deepcopy(s) for s in inputs)
    for source in inputs:
        source.cell_lineage={r['row_id']:_cell_inputs(source,r) for r in source.table}
    _guard(op,inputs,params,facts)
    if op in ('filter','sort'): return _subset(op,inputs[0],params)
    s=inputs[0]
    jobs=_jobs(op,inputs,params,facts)
    field='value'
    template=deepcopy(_column(s,s.value_field))
    template.update(name=field,label=op,flag_column=None,coverage_column=None,value_origin_column=None,base_period=None)
    if op in ('ratio','share','cagr'):
        template.update(unit_code='ratio' if op=='ratio' else 'percent',unit_dimension='dimensionless',scale_to_base='1' if op=='ratio' else '0.01',
                        measure_kind='rate',additive_axes=[],time_rollup='none',geo_rollup='none',price_basis=None,currency=None)
    if op=='aggregate' and params['fn']=='count':
        template.update(unit_code='count',unit_dimension='dimensionless',scale_to_base='1',measure_kind='index')
    if op=='unit_scale':
        from .unit_scales import target
        template.update(unit_code=params['unit'],scale_to_base=target(template,params['unit'])['scale'])
    country_stat=op=='aggregate' and params['across']=='geo'
    keys=('geo_left','geo_right') if op in BINARY and params['left']['geo'] is not None else ('scope',) if country_stat else ('geo',)
    cols=[column(k) for k in keys]+[column('period','period'),template]
    result=replace(s,table=[],columns=cols,row_lineage={},cell_lineage={},series_key=keys,row_key=(*keys,'period'),
                   value_field=field,period_field='period',frequency='A' if op=='roll_up' else s.frequency,group_proofs=None)
    result.grain='pair_series' if keys==('geo_left','geo_right') else 'scalar' if country_stat else 'cross_section' if op in ('cagr','aggregate') else s.grain
    if op in BINARY or op=='aggregate':
        from .operation_shapes import derived_identities
        result.metric_id,result.definition_id=derived_identities(op,inputs,params)
    if op in BINARY: result.relation=op
    numeric_jobs=[]
    reasons=[]
    diagnostics=[]
    for dims,deps,expected in jobs:
        values=[(slot,row,role) for slot,row,role in deps if role!='selection_context']
        cells=[row['cells'][inputs[slot].value_field] for slot,row,_ in values if row is not None]
        observed=sum(c['value'] is not None for c in cells)
        missing=observed!=expected
        partial=any('partial' in c['cell_flags'] for c in cells)
        reason=None
        if country_stat:
            if partial: reason=('undefined_calculation','Partial publisher values cannot enter country statistics.')
            elif not observed or observed*3<expected*2: reason=('below_coverage_floor',f'{observed}/{expected} reporting countries; below the two-thirds display floor.')
        elif (missing and not (op=='aggregate' and params['missing']=='available' and observed)) or partial:
            details=[('absent observation: not_observed' if row is None else
                      row['values'][inputs[slot].period_field]+': '+str(row['cells'][inputs[slot].value_field]['missing_reason'] or 'partial input'))
                     for slot,row,_ in values if row is None or row['cells'][inputs[slot].value_field]['value'] is None
                     or 'partial' in row['cells'][inputs[slot].value_field]['cell_flags']]
            reason=('incomplete_period' if op in ('window','roll_up') else 'undefined_calculation',
                    'Required input missing or partial; no substitution. '+'; '.join(details))
        if op=='share' and any('derived' in c['cell_flags'] for c in cells):
            raise CalculationError('P-GEO-1','Share requires native published cells, never computed totals.')
        if not reason and op in ('ratio','share') and _decimal(cells[1]['value'])==0:
            reason=('undefined_calculation','The denominator is zero.')
        if not reason and op=='cagr':
            if any(_decimal(c['value'])<=0 for c in cells) or any(row and 'break' in row['cells'][inputs[slot].value_field]['cell_flags'] for slot,row,_ in deps):
                reason=('undefined_calculation','CAGR requires positive endpoints and no series break.')
        reasons.append(reason)
        numeric_jobs.append([] if reason else [row['cells'][inputs[slot].value_field]['value'] for slot,row,role in values
                                               if row is not None and row['cells'][inputs[slot].value_field]['value'] is not None])
    numbers=engine.arithmetic(op,numeric_jobs,params,scales=[_column(x,x.value_field)['scale_to_base'] for x in inputs],frequency=s.frequency) if any(numeric_jobs) else [None]*len(jobs)
    for n,((dims,deps,expected),value,reason) in enumerate(zip(jobs,numbers,reasons)):
        rid='arith:'+_digest([params['id'],op,dims,[r['row_id'] if r else None for _,r,_ in deps]])
        cells=[r['cells'][inputs[slot].value_field] for slot,r,role in deps if r and role!='selection_context' and r['cells'][inputs[slot].value_field]['value'] is not None]
        edges=_lineage([e for slot,r,role in deps if r for e in _role(inputs[slot].cell_lineage[r['row_id']][inputs[slot].value_field],role,params['id'])])
        derived=_missing(*reason) if reason else _derived_cell(value,cells)
        if country_stat:
            observed=len(cells)
            if observed<expected and value is not None: derived['cell_flags']=sorted(set(derived['cell_flags'])|{'partial'})
            proof=dict(origin='computed_group',published_series_id=None,definition_id=result.definition_id,
                       expected_member_ids={dims['period']:list(facts.expected_geos)},
                       observed_member_ids={dims['period']:[r['values']['geo'] for _,r,_ in deps if r and r['cells'][s.value_field]['value'] is not None]})
            if observed: result.group_proofs={_json({k:dims[k] for k in keys}):proof}
            text=CAVEATS['median' if params['fn']=='median' else 'aggregate']+f' Reporting countries: {observed}/{expected}.'
            diagnostics.append(_diagnostic('A-CAV-1',text,params['id'],[rid]))
        row=dict(row_id=rid,values=dims|{field:derived['value']},cells={field:derived},
                 evidence_ids=sorted({e for _,r,_ in deps if r for e in r['evidence_ids']}))
        if op=='aggregate' and not country_stat and params['fn'] in ('min','max'):
            row['values']['extreme_periods']=', '.join(r['values'][s.period_field] for _,r,_ in deps
                if r and r['cells'][s.value_field]['value'] is not None and value is not None
                and _decimal(r['cells'][s.value_field]['value'])==_decimal(value))
        result.table.append(row); result.row_lineage[rid]=edges; result.cell_lineage[rid]={field:edges}
    if op=='roll_up': diagnostics.append(_diagnostic('A-CAV-1',CAVEATS['roll_up'],params['id'],[r['row_id'] for r in result.table]))
    if op=='aggregate' and not country_stat:
        if params['fn'] in ('min','max'): result.columns.append(column('extreme_periods'))
        diagnostics.append(_diagnostic('A-CAV-1','Time statistic over the requested periods; count uses observed cells. A sum is cumulative transport, not distinct cargo.',params['id'],[r['row_id'] for r in result.table]))
    if op=='cagr': diagnostics.append(_diagnostic('APPROXIMATE_CAGR','CAGR uses numeric exponentiation, approximated and rounded to 12 decimal places, half away from zero.',params['id'],[r['row_id'] for r in result.table]))
    result.caveats=tuple(dict.fromkeys((*s.caveats,*(d['message'] for d in diagnostics if d['code'] in ('A-CAV-1','APPROXIMATE_CAGR')))))
    from .core import _display_groups
    result,group_diagnostics=_display_groups(result)
    return result,diagnostics+group_diagnostics


def cell_metadata(source):
    """Persist the same frozen membership counts used for partial-cell display."""
    from fractions import Fraction
    from .verify_arithmetic import rounded
    result={}
    for row in source.table:
        proof=(source.group_proofs or {}).get(_json({k:row['values'][k] for k in source.series_key}))
        if not proof: continue
        period=row['values'][source.period_field]
        expected=set(proof['expected_member_ids'].get(period,()))
        observed=set(proof['observed_member_ids'].get(period,()))
        if expected:
            result[row['row_id']]={source.value_field:{'coverage':dict(
                scope='group:'+_digest(proof)[:32],observed=len(observed),expected=len(expected),
                fraction=rounded(Fraction(len(observed),len(expected))),weight_fraction=None,
                missing_members=sorted(expected-observed),not_applicable_members=[],
                observed_periods=1,expected_periods=1,method='count',floor='2/3')}}
    return result
