"""A zero-page publication port must not loosen PDF's page-image requirements."""
from copy import deepcopy

import pytest

from .test_native_admission import inputs
from .test_native_publication_rows import prepared_rows


def request(handoff):
    from railway_engine.documents.native.tables import normalize_native
    from railway_engine.documents.publication.lineage import parse_inputs
    data, prepared, context, result = prepared_rows(inputs()[0], handoff)
    images = dict(artifact_sha=prepared.model["document_key"], renderer_version="unpaginated/1", pages=[])
    normalized = normalize_native(prepared, data, dict(locale="hu", publisher_family="hungarian_official", symbol_policy_version="1"))
    return dict(draft=prepared.model, images=images, normalized_tables=normalized, reading_context=context,
        input_manifest=parse_inputs(prepared.model, images, context, settings={}, code_path=__file__),
        family_update=dict(families=["passages","tables"], pages=None, expected_manifest_sha=None))


def test_native_publication_accepts_no_pages_without_weakening_pdf(handoff):
    from railway_engine.documents.parse.contracts import validate
    body = request(handoff)
    validate("native-publication", body)
    with pytest.raises(ValueError, match="contract violation"):
        validate("internal-ports", body, "PublishDocumentRequest")


@pytest.mark.parametrize("change", ["pdf", "page", "rendered", "extra"])
def test_native_publication_contract_refuses_crossed_boundaries(handoff, change):
    from railway_engine.documents.parse.contracts import validate
    body = deepcopy(request(handoff))
    if change == "pdf":
        body["draft"]["source"]["media_type"] = "application/pdf"
    elif change == "page":
        body["images"]["pages"] = [{}]
    elif change == "rendered":
        body["images"]["renderer_version"] = "pdfium/1"
    else:
        body["bypass"] = True
    with pytest.raises(ValueError, match="contract violation"):
        validate("native-publication", body)
