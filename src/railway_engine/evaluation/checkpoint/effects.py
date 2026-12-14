"""Versioned symbolic projections of saved widget edits, with exact pinned data."""
from copy import deepcopy
from railway_engine.review import canonical, digest
from railway_engine.calculations.contracts import validator
from jsonschema import ValidationError

REVISION='symbolic-v1'


def result_projection(result, symbols):
    if set(result)!={'columns','data','lineage'}:
        raise ValueError('unknown result projection fields')
    rows=[];row_keys={}
    for row in result['data']:
        if 'passage_id' in row:
            from railway_engine.documents.parse.contracts import validate
            validate('document-read',row)
            if result['columns'] or result['lineage']:
                raise ValueError('document result has unbound columns or lineage')
            key='passage:'+digest(row)
            if key in row_keys.values():raise ValueError('ambiguous structural row key')
            row_keys[f"{row['passage_id']}:{row['start']}:{row['end']}"]=key
            rows.append(dict(key=key,passage=deepcopy(row)))
            continue
        if set(row)!={'row_id','values','cells','evidence_ids'}:
            raise ValueError('unknown result row fields')
        lineage=[]
        for edge in result['lineage']:
            if edge['output_row_key']!=row['row_id']:continue
            if set(edge)-{'output_row_key','output_column','input_record_id','role','step_id','decision_id','workspace_id','result_id'}:
                raise ValueError('unknown lineage fields')
            lineage.append({k:(symbols.get(v,v) if k=='step_id' else v) for k,v in edge.items() if k not in ('output_row_key','workspace_id','result_id')})
        keys={k:v for k,v in row['values'].items() if k not in row['cells']}
        key=digest([keys,sorted((e['input_record_id'],e['role'],e.get('output_column','*')) for e in lineage)])
        if key in row_keys.values():raise ValueError('ambiguous structural row key')
        row_keys[row['row_id']]='row:'+key
        rows.append(dict(key='row:'+key,values=row['values'],cells=row['cells'],evidence_ids=row['evidence_ids'],
                         lineage=sorted(lineage,key=canonical)))
    return dict(columns=result['columns'],rows=rows),row_keys


def project_widget(snapshot, *, alias, resolver):
    spec=deepcopy(snapshot['spec'])
    try:validator('schema/widget.schema.json').validate(spec)
    except ValidationError as exc:raise ValueError('invalid widget projection') from exc
    symbols={spec['id']:alias}
    for group in ('sources','steps','params','controls','interactions','annotations'):
        for i,item in enumerate(spec[group],1):
            if item['id'] in symbols:raise ValueError('duplicate structural identity')
            symbols[item['id']]=f'{group}-{i}'
    data={};row_symbols={}
    for source in spec['sources']:
        projected,keys=result_projection(resolver.result(source['handle']),symbols)
        data[symbols[source['id']]]=projected
        row_symbols.update(keys)
        symbols[source['handle']]='result:'+digest(projected)
        # Runtime row IDs affect the stored source hash; replace it with its resolved content hash.
        source['snapshot_hash']=digest(projected)
    final,keys=result_projection(resolver.result(spec['provenance']['lineage_root']),symbols)
    row_symbols.update(keys);symbols.update(row_symbols)
    def replace(value, key=None):
        if isinstance(value,dict):return {k:replace(v,k) for k,v in value.items()}
        if isinstance(value,list):return [replace(v,key) for v in value]
        if isinstance(value,str) and (key in ('id','handle','source_id','right_source','param_id','item_id','layer_id','annotation_id','base_item','row_ids','step_id') or key=='source_handles'):
            return symbols.get(value,value)
        return value
    # Generated hashes, run identity and wall clock are not semantic state. All
    # semantic material they describe is kept above, including complete row lineage.
    provenance=spec.pop('provenance')
    spec['provenance']={k:provenance[k] for k in ('executor','coverage','warnings')}
    return dict(revision=REVISION,spec=replace(spec),sources=data,result=final)


def normalise_effects(before, after, *, aliases, resolver):
    names=dict(aliases);heads={};effects=[]
    for snapshot in before:
        ident=snapshot['widget_id']
        if ident not in names:raise ValueError('starting widget needs a declared alias')
        heads[ident]=project_widget(snapshot,alias=names[ident],resolver=resolver)
    for snapshot in after:  # Audit commit order is significant; never sort or deduplicate edits.
        ident=snapshot['widget_id'];old=heads.get(ident)
        if ident not in names:
            number=1
            while 'widget-'+str(number) in names.values():number+=1
            names[ident]='widget-'+str(number)
        operation=snapshot['operation']
        if operation not in ('create','rescale','append','annotate','undo'):raise ValueError('unknown widget operation')
        new=project_widget(snapshot,alias=names[ident],resolver=resolver)
        effects.append(dict(widget_alias=names[ident],operation=operation,path='/'+REVISION,
            before=None if old is None else canonical(old),after=canonical(new)))
        heads[ident]=new
    return effects
