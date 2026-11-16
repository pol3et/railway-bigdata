"""Lossless private storage; repeated values never erase occurrence identities."""
import json

import pytest

from railway_engine.calculations import CalculationError
from railway_engine.tools.evidence.capture_refs import pack, unpack


def test_roundtrip_preserves_duplicates_order_scalars_and_unicode():
    captures = [dict(record_id=str(i), selector={"quote": "🚆 Cafe\u0301", "row": i},
                     record={"value": "0.0100", "flags": [True, 1, 1.0, None, False]},
                     fetch_id="same-capture", reading_id="same-reading") for i in range(40)]
    captures.append(captures[0])
    packed = pack(captures)
    assert unpack(json.loads(json.dumps(packed))) == captures
    assert len(json.dumps(packed, ensure_ascii=False)) < len(json.dumps(captures, ensure_ascii=False))
    assert type(unpack(pack([True, 1, 1.0]))[0]) is bool
    assert type(unpack(pack([True, 1, 1.0]))[1]) is int
    assert type(unpack(pack([True, 1, 1.0]))[2]) is float
    assert packed == pack(captures)
    expanded = unpack(packed)
    expanded[0]["record"]["flags"].append("local mutation")
    assert expanded[-1]["record"]["flags"] == captures[-1]["record"]["flags"]


def test_legacy_snapshot_remains_readable():
    original = [{"record_id": "old", "selector": {"raw": "unchanged"}}]
    assert unpack(original) == original


@pytest.mark.parametrize("change", [
    lambda p: p.update(root=-1),
    lambda p: p.update(root=True),
    lambda p: p.update(format="unknown"),
    lambda p: p["nodes"].append(["a", len(p["nodes"])]),
    lambda p: p["nodes"].append(["d", 999]),
])
def test_invalid_storage_refuses_safely(change):
    packed = pack([{"id": "x"}])
    change(packed)
    with pytest.raises(CalculationError):
        unpack(packed)


def test_compressed_large_snapshot_roundtrip_keeps_legacy_readable():
    rows = [{'id': i, 'quote': 'source text ' * 100 + str(i), 'flags': [None, True]} for i in range(8000)]
    original = pack(rows)
    assert len(json.dumps(original).encode()) > 8 * 1024 * 1024
    compressed = pack(rows, compress=True)
    assert len(json.dumps(compressed).encode()) < 1024 * 1024
    assert unpack(json.loads(json.dumps(compressed))) == rows
    assert unpack(original) == rows
    assert pack(rows, compress=True) == compressed


@pytest.mark.parametrize('damage', ['base64', 'truncated', 'trailing', 'oversized', 'nested', 'json'])
def test_compressed_invalid_or_oversized_input_refuses(damage):
    import base64
    import zlib
    from railway_engine.tools.evidence.capture_refs import MAX_REFERENCE_BYTES
    packed = pack([{'id': 'safe'}], compress=True)
    raw = base64.b64decode(packed['data'])
    if damage == 'base64':
        packed['data'] = '!'
    elif damage == 'truncated':
        packed['data'] = base64.b64encode(raw[:-1]).decode()
    elif damage == 'trailing':
        packed['data'] = base64.b64encode(raw + b'junk').decode()
    elif damage == 'oversized':
        packed['data'] = base64.b64encode(zlib.compress(b' ' * (MAX_REFERENCE_BYTES + 1))).decode()
    elif damage == 'nested':
        packed['data'] = base64.b64encode(zlib.compress(json.dumps(packed).encode())).decode()
    else:
        packed['data'] = base64.b64encode(zlib.compress(b'not JSON')).decode()
    with pytest.raises(CalculationError):
        unpack(packed)
