"""Schema-directed protocol-6 mapping; nested shared contracts stay unchanged."""
import json
import re
from railway_engine.calculations.contracts import validator, _schemas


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
    if 'anyOf' in schema:
        branch=next((s for s in schema['anyOf'] if s.get('type')!='null'),{})
        return project(value,branch,root)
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
    part=dict(id=event['part_id'],type=event['type'],data=project(event['data'],branch['properties']['data'],root))
    if event['type']=='data-source':
        d=event['data']
        part['data']['verification']=('raw_verified' if d['retention']=='original_bytes' else 'excerpt_verified') if d['strength'] in ('native_verified','text_layer_verified') else 'unverified'
    validator('schema/stream-client.schema.json').validate(part)
    return part


def frame(chunk):
    return 'data: '+json.dumps(chunk,ensure_ascii=False,separators=(',',':'))+'\n\n'


def sse(event):
    return 'id: '+str(event['seq'])+'\n'+frame(client_part(event))
