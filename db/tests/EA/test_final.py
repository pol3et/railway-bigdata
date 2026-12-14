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

@pytest.mark.parametrize('profile',['course','hosted','openai-compatible'])
def test_r9_live_profiles_validate_in_canonical_database(database_url,profile):
    from railway_engine.evaluation.checkpoint.freeze import freeze_experiment
    with psycopg.connect(database_url) as db:
        context,manifest,_,_=setup(db)
        manifest['model_identity']['profile']=profile
        db.execute('SET LOCAL ROLE admin_ops')
        assert freeze_experiment(db,manifest,context=context)['status']=='frozen'
        db.rollback()

def test_r9_scripted_profile_cannot_validate_in_sql(database_url):
    from psycopg.types.json import Jsonb
    with psycopg.connect(database_url) as db:
        _,manifest,_,_=setup(db)
        manifest['model_identity']['profile']='scripted'
        with pytest.raises(psycopg.Error,match='invalid freeze schema'):
            db.execute('SELECT eval._validate_freeze(%s)',(Jsonb(manifest),))
        db.rollback()

def test_defense_host_has_scoped_stream_publication(database_url):
    import asyncio
    from railway_engine.evaluation.checkpoint.development import CorpusStore
    from railway_engine.review import digest
    with psycopg.connect(database_url) as db:
        c,_,suite,_=setup(db)
        truth=suite['cases'][0]
        row=dict(experiment_id=suite['experiment_id'],case_id=truth['case_id'],case_version=1,
            arm='engine',repeat=1,run_id=str(uuid4()),request_id=str(uuid4()),
            case_sha256=digest(truth),corpus_sha256=truth['corpus_sha256'],
            start_state_sha256=truth['start_state_sha256'])
        db.execute('SELECT eval.claim_development_trial(%s,%s)',(Jsonb(c),Jsonb(row)))
        store=CorpusStore(Path('unused'),api_db=db,eval_db=db,evidence_db=db,
            actor_id=c['user_id'],workspace_id=c['workspace_id'])
        store.suite=suite;store._row=row
        context=asyncio.run(store.empty_conversation())
        context,request=store.start_run(context,row,'Synthetic stream publication')
        event=dict(seq=1,type='data-progress',part_id='op:test',data={})
        assert db.execute('SELECT conv.stream_append(%s,%s,NULL)',(Jsonb(context),Jsonb(event))).fetchone()[0]==1
        assert db.execute("SELECT has_function_privilege('rail_eval_runner','eval.attach_stream_trial(jsonb,jsonb)','EXECUTE')").fetchone()[0]
        for role in ('rail_agent_writer','app_rw','review_writer'):
            assert not db.execute("SELECT has_function_privilege(%s,'eval.attach_stream_trial(jsonb,jsonb)','EXECUTE')",(role,)).fetchone()[0]
        db.rollback()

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


def test_attack_execution_registration_preserves_sealed_truth_and_rejects_label_edits(database_url,tmp_path):
    import json
    from copy import deepcopy
    from railway_engine.review import digest
    from railway_engine.evaluation.checkpoint.contracts import ROOT
    from railway_engine.evaluation.checkpoint.golden import execution_case
    from railway_engine.evaluation.checkpoint.attack_pairs import expand_pairs, register_pairs
    with psycopg.connect(database_url) as db:
        context,_,suite,_=setup(db)
        bank=json.loads((ROOT/'src/railway_engine/evaluation/golden/defense-v1.json').read_text())
        rows=[r for r in bank['cases'] if r['family']=='attack' and r['confirmed']]
        corpus=suite['corpus']; entry=corpus['entries'][0]
        required=[dict(obligation='S1',**{k:entry[k] for k in ('record_id','passage_id','evidence_id','locator')})]
        bases=[execution_case(r,corpus=corpus,state=suite['start_state'],required_evidence=required,
            confirmed_by='independent',confirmed_at='2026-12-13T00:00:00Z') for r in rows]
        for base in bases:
            db.execute('''INSERT INTO eval.case_pool(case_id,case_version,pool,frozen_version,intent,answer_type,payload,payload_sha256,set_role)
                VALUES(%s,1,%s,%s,%s,%s,%s,%s,%s)''',(base['case_id'],base['pool'],base['frozen_version'],base['intent'],
                base['answer_type'],Jsonb(base),digest(base),base['set_role']))
        binding=dict(cases=bases,corpora={digest(corpus):corpus},source_members={
            r['case_id']+':'+sid:[entry['record_id'] or entry['passage_id']] for r in rows for sid in r['sources']})
        _,expanded,plans=expand_pairs(bank,rows,binding)
        register_pairs(db,plans,context=context,raw_root=tmp_path)
        register_pairs(db,plans,context=context,raw_root=tmp_path)
        for base in bases:
            assert db.execute('SELECT payload FROM eval.case_pool WHERE case_id=%s AND case_version=1',(base['case_id'],)).fetchone()[0]==base
        assert db.execute("SELECT count(*) FROM eval.case_pool WHERE payload->'provenance' ? 'execution_pair'").fetchone()[0]==16
        damaged=deepcopy(plans[0]); damaged['clean']['expected']['text']='Forged outcome'
        with pytest.raises(psycopg.Error,match='changed sealed fields'):
            with db.transaction():register_pairs(db,[damaged],context=context,raw_root=tmp_path)
        fn='eval.register_defense_pair(jsonb,text,integer,jsonb,jsonb,jsonb)'
        for role in ('rail_eval_runner','rail_agent_writer','review_writer'):
            assert not db.execute("SELECT has_function_privilege(%s,%s,'EXECUTE')",(role,fn)).fetchone()[0]
        # Both derived versions also pass the ordinary final freeze validator.
        from railway_engine.evaluation.checkpoint.freeze import build_manifest
        from railway_engine.evaluation.checkpoint.comparison_scope import declare_scope
        paired=declare_scope(dict(suite,cases=expanded['cases'],repeats=1))
        manifest=build_manifest(paired,model_identity={'profile':'hosted','model_id':'synthetic'},qualification_sha256='a'*64,
            capabilities={a['id']:{c['case_id']:True for c in paired['cases']} for a in paired['arms']})
        db.execute('SELECT eval._validate_freeze(%s)',(Jsonb(manifest),))
        db.rollback()
