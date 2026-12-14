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


def test_execution_corpus_includes_published_sources_outside_old_label_cards():
    from railway_engine.evaluation.checkpoint.execution_bindings import execution_corpus
    class Rows:
        def __init__(self,rows):self.rows=rows
        def __iter__(self):return iter(self.rows)
        def fetchall(self):return self.rows
        def fetchone(self):return self.rows[0]
    class Database:
        def execute(self,sql,args=()):
            if 'eval.snapshot' in sql:
                assert set(args[0])=={'original','new-statistics','other-passage','other-record'}
                return Rows([({'entries':[]},)])
            if 'stats.observations_at' in sql:return Rows([('new-statistics',)])
            if 'doc.passage' in sql:return Rows([('other-passage',)])
            if 'core.records_at' in sql:
                assert 'input_manifest_sha IS NOT NULL' in sql
                return Rows([('other-record',)])
            raise AssertionError(sql)
    assert execution_corpus(Database(),{'old':{'entries':[{'record_id':'original','passage_id':None}]}})=={'entries':[]}


def test_large_execution_bindings_keep_the_public_import_bound(tmp_path):
    from railway_engine.evaluation.checkpoint.execution_bindings import load_execution_bindings
    from railway_engine.evaluation.checkpoint.contracts import load_json, MAX_BYTES
    path=tmp_path/'private-bindings.json';path.write_bytes(b'{}'+b' '*MAX_BYTES)
    with pytest.raises(ValueError,match='20 MiB'):load_json(path)
    assert load_execution_bindings(path)=={}
