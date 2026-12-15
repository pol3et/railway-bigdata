"""Bind Q's unchanged decimal/symbol policy to retained native source cells."""
from .admission import NativeInputError
from .sources import digest, replay_many


def grounded_cells(prepared, data, draft):
    if (digest(data) != draft["document_key"] or draft["pages"]
            or prepared.source_map["artifact_sha256"] != draft["document_key"]):
        raise NativeInputError("native_prepared_binding_mismatch")
    cells = [(t, c, f"{t['table_id']}:{c['r']}:{c['c']}") for t in draft["tables"] for c in t["cells"]]
    mapping = prepared.source_map
    if set(mapping["cells"]) != {key for t, c, key in cells}:
        raise NativeInputError("native_cell_content_mismatch")
    blocks = draft["blocks"]
    if set(mapping["blocks"]) != {b["block_id"] for b in blocks}:
        raise NativeInputError("native_block_content_mismatch")
    locations = [mapping["cells"][key] for t, c, key in cells]
    quotes = replay_many(data, locations + [mapping["blocks"][b["block_id"]] for b in blocks])
    for b, quote in zip(blocks, quotes[len(cells):]):
        if b["text"] != quote or b["text_raw"] != quote:
            raise NativeInputError("native_block_content_mismatch")
    result = {}
    for (table, cell, key), location, quote in zip(cells, locations, quotes):
        position = location.get("cell") or location
        if (cell["text_raw"] != quote or table["pages"] or table["title"] is not None
                or key != f"{location['table_id']}:{position.get('r')}:{position.get('c')}"
                or cell["rowspan"] != location.get("rowspan", 1)
                or cell["colspan"] != location.get("colspan", 1)
                or cell["is_header"] != location["is_header"] or cell["source"] != "native"
                or cell["bbox"] is not None or cell["bbox_norm"] is not None):
            raise NativeInputError("native_cell_content_mismatch")
        typed = location.get("typed") or {}
        # Formula text is not a cached result; booleans/errors/dates are not
        # transport quantities even when their serialized value resembles digits.
        allowed = not (typed.get("formula") is not None and typed.get("value") is None)
        allowed &= typed.get("type") not in {"b", "e", "d", "boolean", "date", "time"}
        result[key] = dict(selector=location["selector"], quote=quote, numeric_allowed=bool(allowed))
    return result


def normalize_native(prepared, data, options):
    from railway_engine.documents.tables.normalize import TableNormalizer
    return TableNormalizer(native_grounding=lambda draft:grounded_cells(prepared, data, draft)).normalize_tables(
        prepared.model, options)
