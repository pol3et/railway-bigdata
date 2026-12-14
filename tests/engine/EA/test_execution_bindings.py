"""Execution input repairs retain independent truth and captured content."""
from copy import deepcopy
import pytest
from railway_engine.review import digest


def test_repin_changes_only_version_and_corpus(truth):
    from railway_engine.evaluation.checkpoint.execution_bindings import repin_case
    original=deepcopy(truth)
    corpus={'entries':[]}
    updated=repin_case(truth,corpus,version=3)
    assert truth==original
    assert updated==original | {'case_version':3,'corpus_sha256':digest(corpus)}


def test_source_identity_and_content_must_survive_republication():
    from railway_engine.evaluation.checkpoint.execution_bindings import require_same_sources
    import json
    old=dict(record_id='r',passage_id=None,evidence_id='e',artifact_sha256='a',reading_id='old',
             locator='cell',content=json.dumps(dict(value_num='12',reading_id='old',recorded_at='old')))
    new=old | dict(reading_id='new',content=json.dumps(dict(value_num='12',reading_id='new',recorded_at='new')))
    assert require_same_sources({'entries':[old]},{'entries':[new]}) is None
    for damaged in (new | {'evidence_id':'other'},new | {'artifact_sha256':'other'},
                    new | {'content':json.dumps({'value_num':'13'})}):
        with pytest.raises(ValueError,match='captured source'):
            require_same_sources({'entries':[old]},{'entries':[damaged]})
    with pytest.raises(ValueError,match='captured source'):
        require_same_sources({'entries':[old]},{'entries':[]})
