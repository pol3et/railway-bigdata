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
