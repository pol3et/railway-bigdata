"""Lossless JSON references for private snapshot metadata, expanded at load.

Schemas share dictionary keys; nodes share identical values. Arrays retain order
and multiplicity. All references point backwards, so expansion cannot cycle.
This changes storage only: callers still receive complete capture dictionaries.
"""
import base64
import binascii
import json
import zlib

from railway_engine.calculations import CalculationError

# Storage remains subject to snapshot.MAX_METADATA_BYTES. This independent cap
# bounds allocation before parsing an optionally compressed reference graph.
MAX_REFERENCE_BYTES = 32 * 1024 * 1024
MAX_COMPRESSED_BYTES = 8 * 1024 * 1024


def pack(value, *, compress=False):
    schemas, nodes, schema_ids, node_ids = [], [], {}, {}

    def visit(item):
        if isinstance(item, dict):
            keys = tuple(sorted(item))
            if keys not in schema_ids:
                schema_ids[keys] = len(schemas)
                schemas.append(list(keys))
            node = ["d", schema_ids[keys], *(visit(item[k]) for k in keys)]
            key = tuple(node)
        elif isinstance(item, list):
            node = ["a", *(visit(v) for v in item)]
            key = tuple(node)
        else:
            node = item
            key = (type(item).__name__, item)
        if key not in node_ids:
            node_ids[key] = len(nodes)
            nodes.append(node)
        return node_ids[key]

    root = visit(value)
    result = dict(format="capture-refs/1", schemas=schemas, nodes=nodes, root=root)
    if not compress:
        return result
    raw = json.dumps(result, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode("utf-8")
    if len(raw) > MAX_REFERENCE_BYTES:
        raise CalculationError("ROW_LIMIT_EXCEEDED", "Frozen references exceed their decoded byte bound.")
    payload = zlib.compress(raw)
    if len(payload) > MAX_COMPRESSED_BYTES:
        raise CalculationError("ROW_LIMIT_EXCEEDED", "Frozen references exceed their compressed byte bound.")
    return dict(format="capture-refs/zlib-1", data=base64.b64encode(payload).decode("ascii"))


def unpack(value):
    # Existing v2 manifests predate reference storage.
    if isinstance(value, list):
        return value
    try:
        if isinstance(value, dict) and value.get("format") == "capture-refs/zlib-1":
            if (set(value) != {"format", "data"} or not isinstance(value["data"], str)
                    or len(value["data"]) > 4 * ((MAX_COMPRESSED_BYTES + 2) // 3)):
                raise ValueError
            payload = base64.b64decode(value["data"], validate=True)
            if len(payload) > MAX_COMPRESSED_BYTES:
                raise ValueError
            decoder = zlib.decompressobj()
            raw = decoder.decompress(payload, MAX_REFERENCE_BYTES + 1)
            if (len(raw) > MAX_REFERENCE_BYTES or not decoder.eof
                    or decoder.unconsumed_tail or decoder.unused_data):
                raise ValueError
            value = json.loads(raw.decode("utf-8"))
        if not isinstance(value, dict) or set(value) != {"format", "schemas", "nodes", "root"}:
            raise ValueError
        if value["format"] != "capture-refs/1":
            raise ValueError
        schemas, nodes, root = value["schemas"], value["nodes"], value["root"]
        if not isinstance(schemas, list) or not isinstance(nodes, list):
            raise ValueError
        for schema in schemas:
            if (not isinstance(schema, list) or any(not isinstance(k, str) for k in schema)
                    or len(set(schema)) != len(schema)):
                raise ValueError
        if type(root) is not int or not 0 <= root < len(nodes):
            raise ValueError
        for i, node in enumerate(nodes):
            if isinstance(node, list):
                if not node or node[0] not in ("a", "d"):
                    raise ValueError
                if node[0] == "d":
                    if (len(node) < 2 or type(node[1]) is not int or not 0 <= node[1] < len(schemas)
                            or len(node) != len(schemas[node[1]]) + 2):
                        raise ValueError
                    refs = node[2:]
                else:
                    refs = node[1:]
                if any(type(ref) is not int or not 0 <= ref < i for ref in refs):
                    raise ValueError
            elif node is not None and type(node) not in (str, int, float, bool):
                raise ValueError

        def expand(ref):
            node = nodes[ref]
            if not isinstance(node, list):
                return node
            if node[0] == "a":
                return [expand(r) for r in node[1:]]
            return {k: expand(r) for k, r in zip(schemas[node[1]], node[2:])}

        # Expand each occurrence independently: callers may mutate returned rows.
        result = expand(root)
        if not isinstance(result, list):
            raise ValueError
        return result
    except (KeyError, TypeError, ValueError, IndexError, RecursionError, binascii.Error, zlib.error):
        raise CalculationError("INVALID_ARGUMENT", "Invalid frozen capture references.") from None
