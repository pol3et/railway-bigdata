import json
from uuid import uuid4
import pytest


def spec():
    p = str(uuid4())
    return dict(
        project_id=p,
        assignee=str(uuid4()),
        relations=[
            dict(
                subject_id=str(uuid4()),
                predicate="about",
                object_id=p,
                evidence_ids=[str(uuid4())],
            )
        ],
    )


def test_spec_bounded_closed_and_exact():
    from railway_engine.review.project.service import load_spec

    s = spec()
    assert load_spec(json.dumps(s).encode()) == s
    for data in [
        b'{"x":1,"x":2}',
        b'{"x":NaN}',
        b" " * 1048577,
        json.dumps(s | {"extra": True}).encode(),
        json.dumps(s | {"relations": s["relations"] * 2}).encode(),
        json.dumps(s | {"relations": []}).encode(),
    ]:
        with pytest.raises(ValueError):
            load_spec(data)


def test_spec_contract_rejects_non_scalar_fields():
    from railway_engine.review.project.service import load_spec

    s = spec()
    for key, value in [("predicate", []), ("evidence_ids", [{}])]:
        s["relations"][0][key] = value
        with pytest.raises(ValueError):
            load_spec(json.dumps(s).encode())
        s = spec()
