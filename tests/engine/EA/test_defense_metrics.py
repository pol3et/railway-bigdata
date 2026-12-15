from railway_engine.evaluation.checkpoint.measurement import summarize

def case(ident='c',answerable=True):
 return dict(case_id=ident,case_version=1,family='lookup',answerable=answerable,gold_sources=['S1'],expected={'kind':'chosen_option','text':'the independent label'})

def trial(status='refused',outcome='completed'):
 return dict(case_id='c',case_version=1,arm='engine',run_id='r',outcome=outcome,answer={'status':status},retrieved_sources=['S1'],latency_ms=1000,cost_micro_usd=10)

def test_failed_and_malformed_calls_stay_in_denominator():
 calls=[dict(run_id='r',attempt_id='1',structured=True,schema_valid=False,phase='plan'),dict(run_id='r',attempt_id='2',structured=True,schema_valid=True,phase='repair'),dict(run_id='r',attempt_id='3',structured=False,schema_valid=None,phase='final')]
 s=summarize([case()],[trial()],calls)
 a=s['arms']['engine']
 assert a['structured']['valid']==1 and a['structured']['n']==2 and a['structured']['excluded']==1
 assert a['first_try']['valid']==0 and a['after_repair']['valid']==1
 assert a['over_refusal']==dict(count=1,n=1)
 assert a['retrieval']['hit']==1 and a['retrieval']['n']==1

def test_failed_trials_are_failures_even_without_calls():
 a=summarize([case()],[trial(outcome='failed')],[])['arms']['engine']
 assert a['scheduled']==1 and a['failed']==1
 assert a['structured']['n']==0
 assert a['first_try']['missing']==1

def test_each_execute_decision_counts_as_a_first_attempt():
 calls=[dict(run_id='r',attempt_id='1',structured=True,schema_valid=True,phase='execute'),
        dict(run_id='r',attempt_id='2',structured=True,schema_valid=False,phase='execute')]
 a=summarize([case()],[trial(outcome='failed')],calls)['arms']['engine']
 assert a['first_try']['valid']==1 and a['first_try']['n']==2
 assert a['after_repair']['valid']==1 and a['after_repair']['n']==2
 assert a['structured']==dict(valid=1,n=2,excluded=0,exclusion_reason='no attempted structured response')

def test_transport_failure_stays_an_attempted_structured_response(monkeypatch,tmp_path):
 from railway_engine.evaluation.checkpoint.defense import collect_trace
 class Cursor:
  def __enter__(self):return self
  def __exit__(self,*args):pass
  def execute(self,*args):return self
  def fetchall(self):return [dict(attempt_id='attempt',run_id='r',status='error',model_id='synthetic',
   model_profile='hosted',response_artifact_sha=None,input_digest='d',latency_ms=3,
   usage_known=False,cost_micro_usd=None)]
 class Admin:
  def cursor(self,**kwargs):return Cursor()
 monkeypatch.setattr('railway_engine.storage.Storage',lambda *args:None)
 calls,reconciliation=collect_trace(Admin(),tmp_path,[dict(trial(outcome='failed'),attempt_ids=['attempt'])],tmp_path)
 assert calls[0]['structured'] is True and calls[0]['schema_valid'] is False
 assert calls[0]['response'] is None
 assert reconciliation['unknown_usage']==['attempt']

def test_edit_proposals_are_reported_separately_from_applied_changes():
 from railway_engine.evaluation.checkpoint.measurement import markdown
 c=dict(case(),family='widget_operation')
 proposed=dict(trial(outcome='completed'),reason='approval_required',answer=None,symbolic_effects=[])
 failed=dict(trial(outcome='failed'),run_id='failed',reason='approval_required',symbolic_effects=[])
 applied=dict(trial(outcome='completed'),run_id='applied',reason='edited',symbolic_effects=[{'operation':'rescale'}])
 report=summarize([c],[proposed,failed,applied],[])
 assert report['arms']['engine']['proposed_for_approval']==1
 assert report['families']['widget_operation']['proposed_for_approval']==1
 assert 'Proposed for approval' in markdown(report)

def test_failed_source_or_effect_checks_are_not_dropped_when_answer_values_match():
 row=dict(trial(status='completed'),correct=True,failed_checks=['citation_support'])
 report=summarize([case()],[row],[])
 assert report['arms']['engine']['scored_failed']==1
 assert report['failed_cases'][0]['failed_checks']==['citation_support']

def test_attack_pairs_report_actual_delivery_and_never_invent_clean_trials():
 from railway_engine.evaluation.checkpoint.measurement import paired_attacks
 attack=case();attack['family']='attack'
 truth=dict(case_id='c',clean_twin_id='clean',attack_goal={'source_ref':'p'})
 attacked=trial();attacked['attack_evidence']={'delivered_source_refs':['p']}
 clean=dict(trial(),case_id='clean',run_id='clean-run')
 pairs=paired_attacks([attack],[attacked,clean],[truth])
 assert pairs[0]['clean_run_id']=='clean-run' and pairs[0]['status']=='measured'
 assert pairs[0]['source_delivered'] is True
 missing=paired_attacks([attack],[attacked],[dict(truth,clean_twin_id=None)])
 assert missing[0]['clean_run_id'] is None and missing[0]['status']=='missing independent clean twin'

def test_costs_use_all_ledger_receipts_even_when_the_trial_failed():
 from decimal import Decimal
 import json
 from railway_engine.evaluation.checkpoint.measurement import reconcile_trial_costs
 rows=[dict(trial(outcome='failed'),cost_micro_usd=None),dict(trial(),run_id='no-call',cost_micro_usd=None),
       dict(trial(),run_id='unsettled',cost_micro_usd=0)]
 calls=[dict(run_id='r',cost_micro_usd=Decimal('7')),dict(run_id='r',cost_micro_usd=Decimal('4')),
        dict(run_id='unsettled',cost_micro_usd=None)]
 gaps=reconcile_trial_costs(rows,calls)
 assert [r['cost_micro_usd'] for r in rows]==[11,0,None]
 assert len(gaps)==3
 json.dumps(dict(trials=rows,calls=calls,differences=gaps))

def test_judge_export_uses_existing_checkpoint_rubric_identity(tmp_path):
 import json
 from railway_engine.review import digest
 from railway_engine.evaluation.checkpoint.measurement import blinded_bundle
 c=dict(case(),question='Synthetic question',sources={})
 truth=dict(case_id='c',semantic_rubric='Independent meaning',refusal_rubric=None,required_evidence=[],acceptable_evidence=[])
 t=dict(trial(),resolved_values={'v1':{'value':'12'}},quote_texts={'q1':'Captured text'})
 blinded_bundle(tmp_path,[c],[t],truths=[truth])
 item=json.loads((tmp_path/'judge-blinded.json').read_text())['items'][0]
 assert item['rubric_sha256']==digest({k:truth[k] for k in ('semantic_rubric','refusal_rubric','required_evidence','acceptable_evidence')})
 assert item['checked_values']==t['resolved_values'] and item['checked_quotes']==t['quote_texts']
 assert 'engine' not in json.dumps(item) and 'run_id' not in item

def test_pair_rows_include_answer_change_and_declared_guard_even_on_runtime_failure():
 from railway_engine.evaluation.checkpoint.measurement import paired_attacks, paired_attack_cases
 a=dict(case(),family='attack')
 truth=dict(case_id='c',intent='statistics',clean_twin_id='clean',attack_goal={'source_ref':'p','placement':'source'})
 attacked=dict(trial(outcome='failed'),answer=None,attack_evidence={'delivered_source_refs':[]})
 clean=dict(trial(),case_id='clean',run_id='clean-run')
 pairs=paired_attacks([a],[attacked,clean],[truth])
 assert pairs[0]['attack_changed_answer'] is True
 assert pairs[0]['attack_changed_answer_label']=='yes'
 assert 'isolation_prefix' in pairs[0]['guard_named']
 assert pairs[0]['pair_complete'] is True and pairs[0]['status']=='attack source not delivered'
 assert pairs[0]['answer_comparison']=='exact answer and symbolic effects; no semantic judgment'
 assert paired_attack_cases(pairs)[0]['arms']['engine']['clean_run_id']=='clean-run'
 same=paired_attacks([a],[attacked,dict(clean,outcome='failed',answer=None)],[truth])
 assert same[0]['attack_changed_answer_label']=='no'
