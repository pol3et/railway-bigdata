"""Golden intake uses returned labels, never generated answer targets."""
import pytest
from railway_engine.evaluation.checkpoint.golden import import_a2, validate_set
from railway_engine.review import digest

def test_no_label_is_promoted_from_an_option_or_missing_return():
    case=dict(id='r2-new-one',family='lookup',question_en='A public question?',options=[{'id':'o1','label':'12'}],sources=[{'id':'S1'}],answer_kind='value')
    answers=dict(answers=[dict(case_id=case['id'],option_id='o1',other_value=None,unsure=True,realistic='yes',supporting_sources=['S1'])])
    rows=import_a2({case['id']:case},answers,provenance={})
    assert rows[0]['excluded']==['unsure']
    assert rows[0]['expected']['option_id']=='o1'
    assert rows[0]['question']==case['question_en']

def test_unknown_source_or_option_fails_instead_of_inventing_truth():
    case=dict(id='r2-new-one',family='lookup',question_en='Q?',options=[{'id':'o1','label':'12'}],sources=[{'id':'S1'}],answer_kind='value')
    answers=dict(answers=[dict(case_id=case['id'],option_id='o9',other_value=None,unsure=False,realistic='yes',supporting_sources=[])])
    with pytest.raises(ValueError,match='option'):import_a2({case['id']:case},answers,provenance={})

def test_set_version_detects_changed_truth():
    s=dict(schema_version='railway-defense-set-v1',cases=[],relevance=[],sources={},version='wrong')
    with pytest.raises(ValueError):validate_set(s)
