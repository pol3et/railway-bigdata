"""Schema-directed protocol-6 mapping with read-only presentation metadata."""
import json
import re
from railway_engine.calculations.contracts import validator, _schemas
from .labels import answer_labels, source_title, widget_labels


def camel(key):
    return re.sub(r'_([a-z])', lambda m:m[1].upper(), key)


def project(value, schema, root):
    if '$ref' in schema:
        uri,_,fragment=schema['$ref'].partition('#')
        if uri and uri != root['$id']:
            return value  # Shared WidgetSpec/CellView/Selection contracts are not camelized.
        target=root
        for key in fragment.lstrip('/').split('/') if fragment else []:
            target=target[key]
        return project(value,target,root)
    if value is None: return None
    if variants := schema.get('anyOf', schema.get('oneOf')):
        # Transport unions are tagged by kind; historical records have no tag.
        # Resolve local refs before selecting, so an Ask question is never
        # projected using the legacy edit-question shape.
        branches=[]
        for branch in variants:
            if '$ref' in branch and branch['$ref'].startswith(root['$id']+'#/$defs/'):
                branch=root['$defs'][branch['$ref'].rsplit('/',1)[1]]
            if branch.get('type')!='null': branches.append(branch)
        if isinstance(value,dict):
            branches=[b for b in branches if b.get('properties',{}).get('kind',{}).get('const')==value.get('kind')]
        if len(branches)!=1:
            raise ValueError('Ambiguous stream union')
        return project(value,branches[0],root)
    if isinstance(value,list):
        return [project(v,schema.get('items',{}),root) for v in value]
    if isinstance(value,dict):
        properties=schema.get('properties',{})
        return {(camel(k) if camel(k) in properties else k):project(v,properties.get(camel(k),properties.get(k,{})),root)
                for k,v in value.items()}
    return value


def client_part(event):
    validator('schema/stream.schema.json').validate(event)
    schemas,_=_schemas()
    root=schemas['https://railway.invalid/contracts/schema/stream-client.schema.json']
    branch=next(b for b in root['oneOf'] if b['properties']['type']['const']==event['type'])
    data=event['data']
    if event['type']=='data-widget': data=widget_labels(data)
    elif event['type']=='data-answer': data=answer_labels(data)
    elif event['type']=='data-source': data=data | {'title':source_title(data)}
    part=dict(id=event['part_id'],type=event['type'],data=project(data,branch['properties']['data'],root))
    if event['type']=='data-source':
        d=event['data']
        part['data']['verification']=('raw_verified' if d['retention']=='original_bytes' else 'excerpt_verified') if d['strength'] in ('native_verified','text_layer_verified') else 'unverified'
    validator('schema/stream-client.schema.json').validate(part)
    return part


def frame(chunk):
    return 'data: '+json.dumps(chunk,ensure_ascii=False,separators=(',',':'))+'\n\n'


def sse(event):
    return 'id: '+str(event['seq'])+'\n'+frame(client_part(event))
