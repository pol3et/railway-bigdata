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
