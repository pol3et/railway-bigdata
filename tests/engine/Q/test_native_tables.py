"""The existing number policy also needs original-cell grounding without pages."""
from dataclasses import replace
from copy import deepcopy
from hashlib import sha256
from uuid import uuid4

import pytest

from tests.engine.E.test_native_preparation import structure_only
from tests.engine.E.conftest import handoff, pdf_bytes
from railway_engine.documents.native.preparation import prepare_native


def prepare(handoff, markup):
    raw = ("<html><body>" + markup + "</body></html>").encode()
    request = dict(handoff, media_type="text/html", artifact_sha256=sha256(raw).hexdigest(), pages=None)
    return raw, prepare_native(raw, request, str(uuid4()), reader=structure_only)


def test_native_numbers_replay_original_cells_and_headers_without_pages(handoff):
    from railway_engine.documents.native.tables import normalize_native
    raw, prepared = prepare(handoff, '<table><tr><th>Route</th><th>2025 EUR</th></tr><tr><th>HU</th><td>1 234,50</td></tr></table>')
    original = deepcopy(prepared.model)
    result = normalize_native(prepared, raw, dict(locale="hu", publisher_family="hungarian_official", symbol_policy_version="1"))
    cell = next(c for c in result["cells"] if not c["is_header"])
    assert cell["value_num"] == "1234.50"
    assert cell["unit"] == "EUR"
    assert cell["row_path"] == ["HU"] and cell["col_path"] == ["2025 EUR"]
    assert cell["strength"] == "native_verified" and not cell["flags"]
    selector, = result["evidence_selectors"]
    assert selector["selector_type"] == "text_span" and selector["quote"] == "1 234,50"
    assert "page" not in selector and "bbox" not in selector
    assert prepared.model == original and prepared.model["pages"] == []


def test_native_grounding_refuses_altered_header_text(handoff):
    from railway_engine.documents.native.tables import normalize_native
    raw, prepared = prepare(handoff, '<table><tr><th>Route</th><th>2025 EUR</th></tr><tr><th>HU</th><td>12,50</td></tr></table>')
    altered = replace(prepared, model=deepcopy(prepared.model))
    altered.model["tables"][0]["cells"][1]["text_raw"] = "2024 HUF"
    with pytest.raises(ValueError, match="native_cell_content_mismatch"):
        normalize_native(altered, raw, dict(locale="hu", publisher_family="hungarian_official", symbol_policy_version="1"))


def test_native_normalization_cannot_use_the_unbound_pure_port(handoff):
    from railway_engine.documents.tables.normalize import TableNormalizer
    raw, prepared = prepare(handoff, '<table><tr><td>12,50</td></tr></table>')
    with pytest.raises(ValueError, match="native table grounding is required"):
        TableNormalizer().normalize_tables(prepared.model, dict(locale="hu", publisher_family="unknown", symbol_policy_version="1"))


def test_page_absence_alone_does_not_qualify_native_numbers():
    from railway_engine.documents.tables.quality import numeric_quality
    cell = dict(value_num="12.5", strength="native_verified", flags=[])
    assert numeric_quality(cell, None, "original_bytes")["verified_numeric"] is False
    assert numeric_quality(cell, None, "original_bytes", native_grounded=True)["verified_numeric"] is True
