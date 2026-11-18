"""Frozen source shapes and structural composition; no language interpretation."""
from dataclasses import dataclass, replace
from hashlib import sha256
import json
from pathlib import Path


@dataclass(frozen=True)
class SourceShape:
    grain: str
    frequency: str
    series_key: tuple[str, ...]
    row_key: tuple[str, ...]
    value_field: str
    semantics_json: str
    metric_id: str
    definition_id: str

    @property
    def semantics(self): return json.loads(self.semantics_json)


def calculations_sha256():
    root=Path(__file__).parent
    files=('core.py','templates.py','cross_section.py','arithmetic.py','operation_shapes.py','verify_arithmetic.py')
    from .arithmetic import CAVEATS_PATH
    from .unit_scales import PATH
    return sha256(b''.join(name.encode()+b'\0'+(root/name).read_bytes() for name in (*files,'unit_scales.py'))+CAVEATS_PATH.read_bytes()+PATH.read_bytes()).hexdigest()


def derived_identities(op, inputs, params):
    from .core import _digest
    arguments={k:v for k,v in params.items() if k not in ('op','id','input')}
    for side in ('left','right'):
        if side in arguments: arguments[side]={'geo':arguments[side]['geo']}
    if op=='aggregate': arguments.setdefault('missing','available')
    return ('derived:'+_digest([op,[s.metric_id for s in inputs]]),
            'derived:'+_digest([op,[s.definition_id for s in inputs],arguments]))


def infer_step(step, inputs):
    from railway_engine.ask.compile import CompileError
    from .arithmetic import BINARY
    op=step['op']; left=inputs[0]; sem=left.semantics
    def require(condition,message):
        if not condition: raise CompileError('STEP_TYPE: '+message)
    shape=left
    if op in ('select_point','change.diff','change.pct','cagr','summary'):
        require(left.grain=='series','endpoint operations need a country series')
        shape=replace(left,grain='table' if op=='summary' else 'cross_section')
    elif op=='rank':
        require(left.grain=='cross_section','rank needs a country cross-section')
        shape=replace(left,grain='table')
    elif op=='top_n':
        require(left.grain=='table','top_n needs a ranked table')
    elif op in ('window','roll_up','rescale.index_base'):
        require(left.grain=='series','time operation needs a country series')
        if op=='roll_up':
            require(left.frequency=='Q' and sem['measure_kind']=='flow' and sem['time_rollup']=='sum','roll_up needs quarterly additive flow')
            shape=replace(left,frequency='A')
        if op=='window' and step['fn']=='sum':
            require(sem['measure_kind']=='flow' and sem['time_rollup']=='sum','summed window needs an additive flow measure')
    elif op=='aggregate':
        require(left.grain in ('series','cross_section','table') and left.series_key==('geo',),'aggregate needs country values')
        if step['across']=='time':
            require(left.grain=='series','time statistic needs a native time series')
            if step['fn']=='sum':
                require(step['missing']=='complete' and sem['measure_kind']=='flow' and sem['time_rollup']=='sum','time sum needs complete additive flow')
            shape=replace(left,grain='cross_section')
        else:
            shape=replace(left,grain='scalar',series_key=('scope',),row_key=('scope','period'))
    elif op=='unit_scale':
        from .unit_scales import target
        from .errors import CalculationError
        try: unit=target(sem,step['unit'])
        except CalculationError as exc: raise CompileError(exc.code) from exc
        sem.update(unit_code=step['unit'],scale_to_base=unit['scale'])
    elif op in BINARY:
        require(len(inputs)==2,'binary operation needs two operands')
        require(all(s.grain in ('series','cross_section') for s in inputs),'binary operation needs unambiguous country operands')
        require(left.frequency==inputs[1].frequency,'binary operands must have the same frequency')
        named=step['left']['geo'] is not None
        require(named==(step['right']['geo'] is not None),'name both countries or align both by geography')
        if op=='geo_difference':
            require(named and step['left']['geo']!=step['right']['geo'],'country gap needs two distinct named countries')
        shape=replace(left,grain='pair_series' if named else left.grain,
                      series_key=('geo_left','geo_right') if named else ('geo',),
                      row_key=('geo_left','geo_right','period') if named else ('geo','period'))
    elif op=='filter':
        from .core import _decimal
        from .errors import CalculationError
        values=step['values']; cmp=step['cmp']
        require(cmp in ('in','not_in') or len(values)==1,'scalar comparisons require one threshold')
        if step['field']=='value':
            try: parsed=[_decimal(v) for v in values]
            except CalculationError as exc: raise CompileError('STEP_TYPE: filter requires finite decimal thresholds') from exc
            require(len(parsed)==len(set(parsed)),'filter thresholds must be distinct numeric values')
        if step['field']=='geo': require('geo' in left.series_key,'this grain has no country column')
    elif op=='sort':
        if step['field']=='geo': require('geo' in left.series_key,'this grain has no country column')
    elif op=='append':
        require(len(inputs)==2 and all(s.grain=='series' for s in inputs),'append needs two compatible series')
        require(all(getattr(left,k)==getattr(inputs[1],k) for k in ('frequency','series_key','row_key','value_field','metric_id','definition_id')),'append source shapes differ')
    else:
        raise CompileError('STEP_TYPE: unregistered operation')
    fields={'change.diff':'difference','change.pct':'percent_change','summary':'difference','rescale.index_base':'indexed'}
    if op in fields: shape=replace(shape,value_field=fields[op])
    if op in ('window','roll_up','aggregate','cagr','unit_scale',*BINARY): shape=replace(shape,value_field='value')
    if op in ('ratio','share','cagr','change.pct','rescale.index_base'):
        percent=op in ('share','cagr','change.pct')
        sem.update(unit_code='percent' if percent else 'index' if op=='rescale.index_base' else 'ratio',
                   unit_dimension='dimensionless',scale_to_base='0.01' if percent else '1',measure_kind='rate' if percent or op=='ratio' else 'index',
                   additive_axes=[],time_rollup='none',geo_rollup='none')
    if op=='aggregate' and step['fn']=='count':
        sem.update(unit_code='count',unit_dimension='dimensionless',scale_to_base='1',measure_kind='index')
    if op in (*BINARY,'aggregate'):
        metric,definition=derived_identities(op,inputs,step)
        shape=replace(shape,metric_id=metric,definition_id=definition)
    return replace(shape,semantics_json=json.dumps(sem,sort_keys=True))
