"""U9/U10: validate the whole return before invoking its one SQL transaction."""
from copy import deepcopy
import pytest
from railway_engine.evaluation.checkpoint.intake import validate_return

def test_malformed_return_has_readable_paths():
    with pytest.raises(ValueError, match="schema_version"):
        validate_return({})

def test_confirmed_labels_need_exactly_one_truth(truth):
    from railway_engine.labelling.golden import make_return
    from railway_engine.review import digest
    from railway_engine.evaluation.checkpoint.contracts import draft_from_case
    item = dict(item_id=truth["confirmed_by"], revision=1, payload=dict(kind="cases", data=draft_from_case(truth)))
    b = dict(bundle_sha256="a"*64, review_bundle=dict(bundle_sha256="b"*64, assignee=truth["confirmed_by"], items=[item]))
    result = make_return(b, {item["item_id"]: truth})
    validate_return(result)
    result["truths"] = []
    with pytest.raises(ValueError, match="exactly one"):
        validate_return(result)

def test_unsure_stays_pending(truth):
    from railway_engine.labelling.golden import make_return
    b = dict(bundle_sha256="a"*64, review_bundle=dict(bundle_sha256="b"*64, assignee=truth["confirmed_by"],items=[]))
    result = make_return(b, {}, unsure={truth["confirmed_by"]: "Need the original source"})
    validate_return(result)
    assert result["truths"] == []
