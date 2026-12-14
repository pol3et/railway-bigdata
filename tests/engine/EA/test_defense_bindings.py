from railway_engine.evaluation.checkpoint.bindings import source_members

def entry(record='r',sha='a',period='2010',geo='HU'):
 import json
 return dict(record_id=record,passage_id=None,artifact_sha256=sha,content=json.dumps(dict(period_key=period,series={'dimensions':{'geo':geo}})))

def test_statistics_card_is_bound_only_to_its_capture_and_explicit_rows():
 source=dict(raw_sha256='a',table=dict(columns=['Country','Year','Value'],rows=[['Hungary','2010','12']]))
 assert source_members(source,[entry(),entry('wrong-year',period='2011'),entry('wrong-capture',sha='b')])==['r']

def test_missing_capture_stays_missing():
 assert source_members(dict(raw_sha256='missing',table=None),[entry()])==[]
