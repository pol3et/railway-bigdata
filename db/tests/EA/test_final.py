"""Synthetic final activation on a leased, migrated Docker database."""
import importlib.util
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4
import psycopg
from psycopg.types.json import Jsonb
import pytest
import sys
sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from infra.containers.test_support import migrated_test_database

@pytest.fixture(scope='module')
def database_url():
    with migrated_test_database(None,'postgresql://postgres@127.0.0.1:55430/postgres') as url:yield url

def setup(db):
    from railway_engine.evaluation.checkpoint.freeze import build_manifest
    from railway_engine.evaluation.checkpoint.intake import import_truth
    root=Path(__file__).resolve().parents[3]
    spec=importlib.util.spec_from_file_location('ea_truth_fixture',root/'db/tests/EH/test_truth.py')
    fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)
    bundle,returned,actor,workspace=fixture.issue(db,set_role='sealed_final')
    import_truth(db,returned,actor_id=actor,workspace_id=workspace)
    case=db.execute('SELECT payload FROM eval.case_pool WHERE case_id=%s',(returned['truths'][0]['truth']['case_id'],)).fetchone()[0]
    owner=str(db.execute("SELECT id FROM app.user_account WHERE platform_role='admin' LIMIT 1").fetchone()[0])
    suite=dict(experiment_id='synthetic-'+uuid4().hex,cases=[case],corpus=bundle['corpus'],start_state=bundle['start_state'],
        arms=[dict(id=a,model='synthetic',config={'live':False}) for a in ('lexical','bounded','engine')],repeats=3)
    from railway_engine.evaluation.checkpoint.comparison_scope import declare_scope
    suite=declare_scope(suite)
    manifest=build_manifest(suite,model_identity={'profile':'course','model_id':'Qwen-synthetic'},qualification_sha256='a'*64,
        capabilities={a['id']:{case['case_id']:False} for a in suite['arms']})
    return dict(workspace_id=workspace,user_id=owner),manifest,suite,actor

def test_final_ports_and_roles(database_url):
    with psycopg.connect(database_url) as db:
        for fn in ('eval.freeze_experiment(jsonb,jsonb)','eval.activate_final(jsonb,text,text)','eval.final_receipt(jsonb,text)'):
            assert db.execute('SELECT to_regprocedure(%s) IS NOT NULL',(fn,)).fetchone()[0]
            for role in ('rail_agent_writer','rail_prompt_builder','review_writer'):
                assert not db.execute('SELECT has_function_privilege(%s,%s,\'EXECUTE\')',(role,fn)).fetchone()[0]

def test_freeze_activation_admission_concurrent(database_url):
    from railway_engine.evaluation.checkpoint.freeze import freeze_experiment, activate_final, final_gate
    from railway_engine.review import digest
    with psycopg.connect(database_url) as db:
        c,m,s,_=setup(db)
        db.execute('SET LOCAL ROLE admin_ops')
        receipt=freeze_experiment(db,m,context=c)
        assert receipt['status']=='frozen'
        assert freeze_experiment(db,m,context=c)==receipt
    def activate(_):
        with psycopg.connect(database_url) as db:
            db.execute('SET LOCAL ROLE admin_ops')
            return activate_final(db,m,context=c)
    with ThreadPoolExecutor(max_workers=2) as pool:receipts=list(pool.map(activate,range(2)))
    assert receipts[0]==receipts[1] and receipts[0]['status']=='activated'
    with psycopg.connect(database_url) as db:
        db.execute('SET LOCAL ROLE rail_eval_runner')
        gate=final_gate(db,m,context=c)
        gate.check_suite(s)
        t=dict(m['schedule'][0],run_id=str(uuid4()),case_sha256=m['cases'][0]['case_sha256'],
               config_sha256=digest(next(a for a in s['arms'] if a['id']==m['schedule'][0]['arm'])),
               corpus_sha256=m['corpus_sha256'],start_state_sha256=s['cases'][0]['start_state_sha256'],freeze_sha256=digest(m))
        first=db.execute('SELECT eval.claim_trial(%s,%s)',(Jsonb(c),Jsonb(t))).fetchone()[0]
        second=db.execute('SELECT eval.claim_trial(%s,%s)',(Jsonb(c),Jsonb(t))).fetchone()[0]
        assert first['admitted'] and not second['admitted']
    # A distinct scheduled identity also exercises the experiment-before-trial
    # lock ordering under concurrent sealed-final admission.
    other=m['schedule'][1]
    t.update(other,config_sha256=digest(next(a for a in s['arms'] if a['id']==other['arm'])))
    def claim(_):
        with psycopg.connect(database_url) as db:
            db.execute('SET LOCAL ROLE rail_eval_runner')
            return db.execute('SELECT eval.claim_trial(%s,%s)',(Jsonb(c),Jsonb(t|{'run_id':str(uuid4())}))).fetchone()[0]
    with ThreadPoolExecutor(max_workers=2) as pool:admissions=list(pool.map(claim,range(2)))
    assert sorted(r['admitted'] for r in admissions)==[False,True]
    assert admissions[0]['run_id']==admissions[1]['run_id']

@pytest.mark.parametrize('damage',['no_activation','actor','changed','exposure'])
def test_activation_rejects_invalid_authority_or_pins(database_url,damage):
    from railway_engine.evaluation.checkpoint.freeze import freeze_experiment,activate_final,final_gate
    with psycopg.connect(database_url) as db:
        c,m,s,reviewer=setup(db)
        if damage=='exposure':
            db.execute("SELECT eval.log_exposure(%s,1,'evaluation_run','prior',%s)",
                (s['cases'][0]['case_id'],Jsonb(dict(actor_id=reviewer,config_sha256='a'*64,report_sha256=None))))
        if damage=='actor':c['user_id']=reviewer
        if damage in ('actor','exposure'):
            with pytest.raises(psycopg.Error):
                with db.transaction():
                    db.execute('SET LOCAL ROLE admin_ops');freeze_experiment(db,m,context=c)
        else:
            db.execute('SET LOCAL ROLE admin_ops');freeze_experiment(db,m,context=c)
            if damage=='changed':
                m['seed']+=1
                with pytest.raises((ValueError,psycopg.Error)):
                    with db.transaction():activate_final(db,m,context=c)
            else:
                db.execute('SET LOCAL ROLE rail_eval_runner')
                with pytest.raises(ValueError,match='activated'):final_gate(db,m,context=c)
        db.rollback()
