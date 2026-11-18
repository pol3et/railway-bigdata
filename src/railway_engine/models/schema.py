"""Lossless local definitions for repeated, expanded provider schema branches."""
from collections import Counter
from copy import deepcopy
import json


def compact_schema(schema):
    """Share identical subschemas without changing the root or any constraint.

    Both provider adapters accept local JSON Schema definitions. Existing
    reference scopes are left intact; only fully expanded schemas are factored.
    Literal values (enum, const, defaults, examples) are never traversed as schemas.
    """
    def encoded(node):
        return json.dumps(node, sort_keys=True, separators=(',', ':'), ensure_ascii=False)

    def children(node, visit):
        result = deepcopy(node)
        for key in ('properties', 'patternProperties', 'dependentSchemas'):
            if isinstance(node.get(key), dict):
                result[key] = {name: visit(child) for name, child in node[key].items()}
        for key in ('items', 'additionalProperties', 'contains', 'not', 'if', 'then', 'else'):
            if isinstance(node.get(key), (dict, bool)):
                result[key] = visit(node[key])
        for key in ('anyOf', 'oneOf', 'allOf', 'prefixItems'):
            if isinstance(node.get(key), list):
                result[key] = [visit(child) for child in node[key]]
        return result

    counts = Counter()
    scoped = False
    def count(node):
        nonlocal scoped
        if not isinstance(node, dict): return node
        if any(key in node for key in ('$ref', '$defs', '$id', '$anchor', '$dynamicRef', '$dynamicAnchor', 'definitions')):
            scoped = True
        counts[encoded(node)] += 1
        return children(node, count)
    count(schema)
    if scoped: return deepcopy(schema)

    definitions, names = {}, {}
    def factor(node):
        if not isinstance(node, dict): return node
        key = encoded(node)
        # Small leaf constraints cost less inline than a definition and refs.
        if counts[key] > 1 and len(key) >= 160:
            if key not in names:
                name = names[key] = 'schema'+str(len(names)+1)
                definitions[name] = children(node, factor)
            return {'$ref': '#/$defs/'+names[key]}
        return children(node, factor)
    result = children(schema, factor)  # Keep the provider's root an object.
    if definitions:
        result['$defs'] = definitions
    return result if len(encoded(result)) < len(encoded(schema)) else deepcopy(schema)
