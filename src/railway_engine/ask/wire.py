"""Strict model tools derived from Ask; the canonical schema remains authoritative.

Patch dialect: ask-field-merge/1. Objects merge, arrays replace, null is a value.
Wire patches use explicit changes so omission can never accidentally clear a field.
"""
from copy import deepcopy
from hashlib import sha256
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker, ValidationError

ROOT = Path(__file__).resolve().parents[3]
ASK_URI = 'https://railway.invalid/contracts/schema/ask.schema.json'
OPERATIONS = ('append', 'rescale.index_base', 'change.diff', 'change.pct',
              'summary', 'select_point', 'rank', 'top_n')
from railway_engine.calculations.arithmetic import OPERATIONS as ARITHMETIC_OPERATIONS
SUPPORTED_OPERATIONS = OPERATIONS + ARITHMETIC_OPERATIONS
TERMINALS = ('submit_plan', 'ask_user', 'decline', 'report_not_held')
LOOKUPS = ('catalogue_search', 'catalogue_coverage')
_ANNOTATIONS = {'$id', '$schema', '$defs', 'title', 'description', 'x-optional', 'x-version', 'uniqueItems'}
_KEYS = {'type', 'properties', 'required', 'additionalProperties', 'items', 'anyOf',
         'oneOf', 'const', 'enum', 'minLength', 'maxLength', 'pattern', 'format',
         'minimum', 'maximum', 'minItems', 'maxItems', '$ref'} | _ANNOTATIONS


def _ask(root=ROOT):
    return json.loads((Path(root) / 'contracts/schema/ask.schema.json').read_text())


def _resolve(node, canonical):
    if '$ref' not in node:
        return node
    prefix = ASK_URI + '#/$defs/'
    ref = node['$ref']
    if set(node) != {'$ref'} or not ref.startswith(prefix):
        raise ValueError('Unknown or combined schema reference')
    key = ref.removeprefix(prefix)
    if key not in canonical['$defs']:
        raise ValueError('Unknown Ask definition')
    return canonical['$defs'][key]


def _nullable(node):
    if Draft202012Validator(node).is_valid(None):
        return node
    return {'anyOf': [node, {'type': 'null'}]}


def _object(properties):
    return dict(type='object', properties=properties, required=list(properties), additionalProperties=False)


def _array(items, low, high):
    return dict(type='array', items=items, minItems=low, maxItems=high)


def _patch_schema(canonical, operations):
    fields = canonical['$defs']['Patch']['properties']
    variants = [_object({'field': {'type': 'string', 'enum': [key]},
                         'value': _project(value, canonical, operations)}) for key, value in fields.items()]
    return _object({'changes': _array({'anyOf': variants}, 1, 15)})


def _project(node, canonical, operations):
    if set(node) - _KEYS:
        raise ValueError('Unsupported schema keywords: ' + ', '.join(sorted(set(node) - _KEYS)))
    if node.get('type')=='object' and set(node.get('properties',{}))=={'metric','from','scope'}:
        fields=node['properties']
        return _object({'metric':_project(fields['metric'],canonical,operations),
                        'from':_project(fields['from'],canonical,operations),
                        'scope':_project(fields['scope'],canonical,operations),
                        'scope_present':{'type':'boolean'}})
    if node.get('$ref') == ASK_URI + '#/$defs/Ref':
        # Closed scalar wire tokens save a nesting level inside alternative Asks.
        return {'type':'string','enum':[kind+':'+str(i) for kind in ('native','reference','step')
                                       for i in range(6 if kind=='step' else 2)]}
    if node.get('$ref') == ASK_URI + '#/$defs/SourceScope':
        text={'type':'string','minLength':1,'maxLength':240}
        fields={'frequency':{'type':'string','enum':['A','Q']}}
        for key in ('frequency','period'):
            fields[key+'_origin_kind']={'type':'string','enum':['heard','context','set','default']}
            fields[key+'_origin_value']=text
        for key in ('from','to','anchor'):
            fields['period_'+key]=_nullable(text)
            fields['period_'+key+'_present']={'type':'boolean'}
        return _object(fields)
    if node.get('$ref') == ASK_URI + '#/$defs/Normalization':
        # Flatten just the denominator on the model wire. The canonical shape
        # keeps its typed entity, while nested assumption alternatives fit the
        # common ten-level limit without dropping provenance or null clearing.
        fields = canonical['$defs']['Normalization']['properties']
        denominator = fields['denominator']['anyOf'][0]['properties']
        return _object({
            'kind': _project(fields['kind'], canonical, operations),
            'denominator_metric': _nullable(_project(denominator['metric'], canonical, operations)),
            'denominator_origin': _nullable(_project(denominator['from'], canonical, operations)),
            'origin': _project(fields['origin'], canonical, operations),
        })
    if node.get('$ref') == ASK_URI + '#/$defs/Step':
        variants = []
        for branch in canonical['$defs']['Step']['oneOf']:
            branch = deepcopy(branch)
            if branch['properties']['op'].get('const') == 'aggregate' and branch['properties'].get('fn',{}).get('const') == 'sum' and branch['properties']['across'].get('const')=='geo':
                continue
            op = branch['properties']['op']
            allowed = [v for v in op.get('enum', [op.get('const')]) if v in operations]
            if allowed:
                branch['properties']['op'] = {'type': 'string', 'enum': allowed}
                variants.append(_project(branch, canonical, operations))
        if not variants:
            # Empty operation lists are represented by an empty steps array by the caller.
            raise ValueError('No safeguarded operations')
        return {'anyOf': variants}
    if '$ref' in node:
        return _project(_resolve(node, canonical), canonical, operations)
    result = {key: deepcopy(value) for key, value in node.items()
              if key not in _ANNOTATIONS | {'properties', 'items', 'oneOf', 'anyOf', 'const'}}
    if 'const' in node:
        result['enum'] = [node['const']]
    if 'enum' in result and 'type' not in result:
        kinds = {type(v) for v in result['enum']}
        if len(kinds) != 1:
            raise ValueError('Mixed enum types are unsupported')
        result['type'] = {str: 'string', bool: 'boolean', int: 'integer', type(None): 'null'}[next(iter(kinds))]
    if node.get('type') == 'object':
        if node.get('additionalProperties') is not False:
            raise ValueError('Open objects are unsupported')
        result['properties'] = {}
        for name, child in node.get('properties', {}).items():
            projected = _project(child, canonical, operations)
            if name not in node.get('required', []):
                # An optional nullable field needs a presence envelope: null means
                # omitted; {value: null} means an explicit canonical clear. This
                # keeps nested assumption patches within the ten-level bound.
                if Draft202012Validator(projected).is_valid(None):
                    projected = _object({'value': projected})
                projected = _nullable(projected)
            result['properties'][name] = projected
        result['required'] = list(result['properties'])
        if 'input_operation' in result['properties']:
            # Keep only concise declaration guidance on the model wire. Saved
            # Asks stay readable, including invalid declarations needing repair.
            for key, child in node['properties'].items():
                if 'description' in child:
                    result['properties'][key]['description'] = child['description']
    if 'items' in node:
        result['items'] = _project(node['items'], canonical, operations)
    if 'oneOf' in node or 'anyOf' in node:
        result['anyOf'] = [_project(child, canonical, operations) for child in node.get('oneOf', node.get('anyOf', []))]
    return result


def _check_depth(node, depth=0):
    depth += node.get('type') in ('object', 'array')
    if depth > 10:
        raise ValueError('Strict schema exceeds ten nesting levels')
    for child in node.get('properties', {}).values():
        _check_depth(child, depth)
    if 'items' in node:
        _check_depth(node['items'], depth)
    for child in node.get('anyOf', []):
        _check_depth(child, depth)


def strict_schema(schema, *, canonical=None, operations=OPERATIONS):
    if not set(operations) <= set(SUPPORTED_OPERATIONS):
        raise ValueError('Operation has no safeguards')
    result = _project(schema, canonical or _ask(), operations)
    _check_depth(result)
    Draft202012Validator.check_schema(result)
    return result


def _schemas(operations=OPERATIONS, root=ROOT):
    canonical = _ask(root)
    ask = strict_schema(canonical, canonical=canonical, operations=operations)
    patch = _patch_schema(canonical, operations)
    text = {'type': 'string', 'minLength': 1, 'maxLength': 240}
    ref = _object({'ask_id': {'type': 'string', 'format': 'uuid'}, 'version': {'type': 'integer', 'minimum': 1}})
    result = {
        'submit_plan': _object({'ask': _nullable(ask), 'patch': _nullable(patch), 'base_ref': _nullable(ref)}),
        'ask_user': _object({'question': text, 'base_ask': ask, 'options': _array(_object({
            'id': text, 'label': text, 'patch': patch}), 2, 4)}),
        'decline': _object({'reason': text, 'alternatives': _array(_object({'label': text, 'ask': ask}), 1, 4)}),
        'report_not_held': _object({
            'measure': text, 'heard': text, 'geo': text, 'geo_heard': text,
            'wants_explanation': {'type':'boolean'},
            'reviewed_metric_ids': _array(text, 0, 100),
            'answerable_ask': _nullable(ask),
        }),
        'wrong_skill': _object({'skill_id': {'type': 'string', 'minLength': 1, 'maxLength': 100}}),
    }
    for name in LOOKUPS:
        result[name] = strict_schema(json.loads((Path(root) / f'contracts/tools/{name}.model.schema.json').read_text()),
                                     canonical=canonical, operations=operations)
    for schema in result.values():
        _check_depth(schema)
    return result


def plan_tools(operations=OPERATIONS, *, phase='plan', second_choice=None):
    """The caller supplies the recorded choice only on the first planning call."""
    if phase not in ('lookup', 'plan', 'repair'):
        raise ValueError('Unknown planning phase')
    schemas = _schemas(operations)
    names = ('catalogue_search',) if phase == 'lookup' else TERMINALS + LOOKUPS
    if second_choice is not None and phase != 'repair':
        if not isinstance(second_choice, str) or not second_choice:
            raise ValueError('Invalid second choice')
        schemas['wrong_skill']['properties']['skill_id']['enum'] = [second_choice]
        names += ('wrong_skill',)
    return [dict(name=name, description='Typed statistics ' + name.replace('_', ' '),
                 strict=True, parameters=schemas[name]) for name in names]


def planning_schema_sha256():
    from railway_engine.models.schema import compact_schema
    schemas = {name: compact_schema(schema) for name, schema in _schemas(SUPPORTED_OPERATIONS).items()}
    return sha256(json.dumps(schemas, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def _transform(value, node, canonical, *, encode=False):
    if node.get('type')=='object' and set(node.get('properties',{}))=={'metric','from','scope'} and isinstance(value,dict):
        if encode:
            return {k:_transform(value.get(k),node['properties'][k],canonical,encode=True)
                    for k in ('metric','from','scope')}|{'scope_present':'scope' in value}
        result={k:_transform(value[k],node['properties'][k],canonical) for k in ('metric','from')}
        if value['scope_present']: result['scope']=_transform(value['scope'],node['properties']['scope'],canonical)
        elif value['scope'] is not None: raise ValueError('Absent source scope must be null')
        return result
    if node.get('$ref') == ASK_URI + '#/$defs/Ref':
        if encode:
            if not isinstance(value,dict) or set(value)!={'kind','index'}: return deepcopy(value)
            return value['kind']+':'+str(value['index'])
        kind,index=value.split(':')
        return {'kind':kind,'index':int(index)}
    if node.get('$ref') == ASK_URI + '#/$defs/SourceScope':
        if encode:
            if not isinstance(value,dict) or set(value)!={'frequency','period'}: return deepcopy(value)
            result={'frequency':value['frequency']['value']}
            for key in ('frequency','period'):
                kind,evidence=next(iter(value[key]['origin'].items()))
                result.update({key+'_origin_kind':kind,key+'_origin_value':evidence})
            for key in ('from','to','anchor'):
                result['period_'+key]=value['period'].get(key)
                result['period_'+key+'_present']=key in value['period']
            return result
        result={'frequency':{'value':value['frequency']},'period':{}}
        for key in ('frequency','period'):
            result[key]['origin']={value[key+'_origin_kind']:value[key+'_origin_value']}
        for key in ('from','to','anchor'):
            if value['period_'+key+'_present']: result['period'][key]=value['period_'+key]
            elif value['period_'+key] is not None: raise ValueError('Absent period field must be null')
        return result
    if node.get('$ref') == ASK_URI + '#/$defs/Normalization' and isinstance(value, dict):
        fields = canonical['$defs']['Normalization']['properties']
        origin_node = fields['denominator']['anyOf'][0]['properties']['from']
        if encode:
            denominator = value.get('denominator')
            return dict(kind=value['kind'], denominator_metric=denominator['metric'] if denominator else None,
                        denominator_origin=_transform(denominator['from'], origin_node, canonical, encode=True) if denominator else None,
                        origin=_transform(value['origin'], fields['origin'], canonical, encode=True))
        metric, origin = value['denominator_metric'], value['denominator_origin']
        if (metric is None) != (origin is None):
            raise ValueError('Denominator metric and origin must both be present or null')
        denominator = None if metric is None else {'metric':metric, 'from':_transform(origin, origin_node, canonical)}
        return dict(kind=value['kind'], denominator=denominator,
                    origin=_transform(value['origin'], fields['origin'], canonical))
    node = _resolve(node, canonical)
    variants = node.get('oneOf', node.get('anyOf'))
    if variants:
        # One exact branch must explain the input; never guess from partial properties.
        if encode:
            matches = [child for child in variants if Draft202012Validator(
                _project(child, canonical, SUPPORTED_OPERATIONS)).is_valid(_transform(value, child, canonical, encode=True))]
        else:
            matches = [child for child in variants if Draft202012Validator(_project(child, canonical, SUPPORTED_OPERATIONS)).is_valid(value)]
        if len(matches) != 1:
            raise ValueError('Ambiguous or invalid wire branch')
        return _transform(value, matches[0], canonical, encode=encode)
    if node.get('type') == 'object' and isinstance(value, dict):
        result = {}
        for key, child in node['properties'].items():
            if key not in value:
                if encode:
                    result[key] = None
                continue
            item = value[key]
            optional = key not in node['required']
            nullable = Draft202012Validator(_project(child, canonical, SUPPORTED_OPERATIONS)).is_valid(None)
            if optional and not encode:
                if item is None:
                    continue
                if nullable:
                    item = item['value']
            transformed = _transform(item, child, canonical, encode=encode)
            result[key] = {'value': transformed} if encode and optional and nullable else transformed
        return result
    if node.get('type') == 'array' and isinstance(value, list):
        return [_transform(item, node['items'], canonical, encode=encode) for item in value]
    return deepcopy(value)


def _encode_patch(value, canonical):
    return {'changes': [{'field': key, 'value': _transform(item, canonical['$defs']['Patch']['properties'][key], canonical, encode=True)}
                        for key, item in value.items()]}


def _decode_patch(value, canonical):
    fields = [entry['field'] for entry in value['changes']]
    if len(fields) != len(set(fields)):
        raise ValueError('Duplicate patch fields')
    return {entry['field']: _transform(entry['value'], canonical['$defs']['Patch']['properties'][entry['field']], canonical)
            for entry in value['changes']}


def encode_ask(value):
    from railway_engine.calculations.contracts import validator
    validator('schema/ask.schema.json').validate(value)
    return _transform(value, _ask(), _ask(), encode=True)


def encode_patch(value):
    from railway_engine.calculations.contracts import validator
    validator('schema/ask.schema.json#/$defs/Patch').validate(value)
    canonical = _ask()
    result = _encode_patch(value, canonical)
    Draft202012Validator(_patch_schema(canonical, SUPPORTED_OPERATIONS)).validate(result)
    return result


def decode_plan_call(name, arguments, *, second_choice=None):
    """Decode one schema-valid call. Compilation/coverage/authorization are separate gates."""
    from railway_engine.calculations.contracts import validator
    try:
        json.dumps(arguments, allow_nan=False)
        schemas = _schemas(SUPPORTED_OPERATIONS)
        if name not in schemas:
            raise ValueError('Unknown planning tool')
        if name == 'wrong_skill':
            if second_choice is None:
                raise ValueError('No recorded second choice')
            schemas[name]['properties']['skill_id']['enum'] = [second_choice]
        Draft202012Validator(schemas[name], format_checker=FormatChecker()).validate(arguments)
        canonical = _ask()
        def ask(value):
            result = _transform(value, canonical, canonical)
            validator('schema/ask.schema.json').validate(result)
            return result
        def patch(value):
            result = _decode_patch(value, canonical)
            validator('schema/ask.schema.json#/$defs/Patch').validate(result)
            return result
        result = deepcopy(arguments)
        if name == 'submit_plan':
            is_patch = result['patch'] is not None
            if (result['ask'] is not None) == is_patch or (result['base_ref'] is not None) != is_patch:
                raise ValueError('Exactly one Ask or a patch with its base reference is required')
            result['patch' if is_patch else 'ask'] = patch(result['patch']) if is_patch else ask(result['ask'])
        elif name == 'ask_user':
            ids = [option['id'] for option in result['options']]
            if len(ids) != len(set(ids)):
                raise ValueError('Duplicate option ids')
            result['base_ask'] = ask(result['base_ask'])
            for option in result['options']: option['patch'] = patch(option['patch'])
        elif name == 'decline':
            for alternative in result['alternatives']: alternative['ask'] = ask(alternative['ask'])
        elif name == 'report_not_held' and result['answerable_ask'] is not None:
            result['answerable_ask'] = ask(result['answerable_ask'])
        elif name in LOOKUPS:
            validator(f'tools/{name}.model.schema.json').validate(result)
        return result
    except (ValidationError, KeyError, TypeError) as exc:
        raise ValueError('Invalid planning tool arguments') from exc


def generated_tools(root=ROOT):
    """Called by contracts/generate.py for both writing and read-only drift checks."""
    schemas = _schemas(SUPPORTED_OPERATIONS,root=root)
    result = {}
    for name in (*TERMINALS, 'wrong_skill'):
        title = ''.join(part.title() for part in name.split('_'))
        for suffix in ('model', 'host'):
            relative = f'contracts/tools/{name}.{suffix}.schema.json'
            uri = 'https://railway.invalid/' + relative
            body = schemas[name] if suffix == 'model' else _object({
                'arguments': {'$ref': f'https://railway.invalid/contracts/tools/{name}.model.schema.json'},
                'context': {'$ref': 'https://railway.invalid/contracts/schema/request-context.schema.json'}})
            result[relative] = json.dumps({'$schema': 'https://json-schema.org/draft/2020-12/schema',
                '$id': uri, 'title': title + ('Arguments' if suffix == 'model' else 'Request'), **body}, indent=2) + '\n'
    return result
