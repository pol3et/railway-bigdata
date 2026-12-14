from railway_engine.evaluation.checkpoint.bindings import source_members

def entry(record='r',sha='a',period='2010',geo='HU'):
 import json
 return dict(record_id=record,passage_id=None,artifact_sha256=sha,content=json.dumps(dict(period_key=period,series={'dimensions':{'geo':geo}})))

def test_statistics_card_is_bound_only_to_its_capture_and_explicit_rows():
 source=dict(raw_sha256='a',table=dict(columns=['Country','Year','Value'],rows=[['Hungary','2010','12']]))
 assert source_members(source,[entry(),entry('wrong-year',period='2011'),entry('wrong-capture',sha='b')])==['r']

def test_missing_capture_stays_missing():
 assert source_members(dict(raw_sha256='missing',table=None),[entry()])==[]

def test_relevance_binding_preserves_issued_pair_and_matches_exact_original_spans():
 from railway_engine.evaluation.checkpoint.bindings import bind_relevance
 label=dict(item_id='issued',evidence_opened=['e1','e2'],expected='about')
 issued=dict(item_id='issued',payload=dict(kind='pairs',data=dict(subject_id='subject',object_id='object',
  evidence_ids=['e1','e2']),review_context=dict(passages=[dict(evidence_id='e1',original='Original cost 12 EUR.'),
  dict(evidence_id='e2',original='Project name')])))
 passages=[dict(id='p1',text='Original cost',page_no=42),dict(id='p2',text='12 EUR.',page_no=42),
  dict(id='p3',text='Project name',page_no=43),dict(id='p4',text='A paragraph mentioning Project name',page_no=43)]
 actual=bind_relevance([label],issued,passages)
 assert actual['issued_item']==issued
 assert actual['items']==[label]
 assert actual['evidence_bindings'][0]['passage_ids']==['p1','p2']
 assert actual['evidence_bindings'][1]['passage_ids']==['p3']

def test_relevance_binding_rejects_another_issuance_and_never_substitutes_page_text():
 import pytest
 from railway_engine.evaluation.checkpoint.bindings import bind_relevance
 label=dict(item_id='issued',evidence_opened=['e1'],expected='about')
 issued=dict(item_id='different',payload={})
 with pytest.raises(ValueError,match='issued item'):
  bind_relevance([label],issued,[])

def test_repeated_preparation_retains_original_corpus_times_and_rejects_changed_evidence():
 import pytest
 from railway_engine.evaluation.checkpoint.bindings import retain_corpus
 original=dict(entries=[{'record_id':'real'}],catalogue_ids=['accepted'],source_asof='original',system_asof='original')
 current=dict(original,source_asof='later',system_asof='later')
 assert retain_corpus(original,current)==original
 with pytest.raises(ValueError,match='frozen A2 corpus'):
  retain_corpus(original,dict(current,entries=[]))

def test_followup_receives_only_the_issued_previous_question_without_relabelling():
 from railway_engine.evaluation.checkpoint.bindings import input_contexts, contextual_question
 from railway_engine.evaluation.checkpoint.contracts import ROOT,load_json
 bank=load_json(ROOT/'src/railway_engine/evaluation/golden/defense-v1.json')
 row=next(r for r in bank['cases'] if r['case_id']=='r2-new-followup-hu-2018')
 contexts=input_contexts(bank,[row])
 text=contextual_question(row['question'],contexts[row['case_id']])
 assert text.endswith('Current user question: And for Hungary?')
 assert 'Austrian railways carry in 2018?' in text and len(text)<=240
 assert row['expected']['text'] not in text
 assert contextual_question(row['question'],None)==row['question']

def test_public_context_must_match_every_arm_configuration_pin():
 import pytest
 from railway_engine.review import digest
 from railway_engine.evaluation.checkpoint.bindings import verified_input_contexts
 contexts={'case':{'previous_user_question':'Issued input'}}
 suite=dict(case_contexts=contexts,arms=[dict(config={'input_contexts_sha256':digest(contexts)})])
 assert verified_input_contexts(suite)==contexts
 suite['case_contexts']={'case':{'previous_user_question':'Changed after freeze'}}
 with pytest.raises(ValueError,match='input context pin'):
  verified_input_contexts(suite)
