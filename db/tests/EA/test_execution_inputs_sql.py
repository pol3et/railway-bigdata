"""Operator-only input derivation preserves labels and existing exposure fences."""
from copy import deepcopy
from uuid import uuid4
import psycopg
from psycopg.types.json import Jsonb
import pytest
from test_final import database_url, setup
from railway_engine.review import digest


def register_artifact(db,corpus):
    sha=digest(corpus)
    db.execute("INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,durability,source_id,retention_class) VALUES(%s,0,'application/json',%s,'trace_log','unique_derived',(SELECT id FROM raw.source LIMIT 1),'unique_derived') ON CONFLICT DO NOTHING",(sha,f'sha256/{sha[:2]}/{sha[2:4]}/{sha}'))


def test_input_only_derivation_is_audited_and_idempotent(database_url):
    with psycopg.connect(database_url) as db:
        context,_,suite,_=setup(db)
        base=suite['cases'][0];old=suite['corpus'];new=deepcopy(old)
        from datetime import datetime, timedelta
        new.update({key:(datetime.fromisoformat(old[key].replace('Z','+00:00'))+timedelta(seconds=1)).isoformat()
                    for key in ('source_asof','system_asof')})
        register_artifact(db,new)
        derived=base | dict(case_version=2,corpus_sha256=digest(new))
        args=(Jsonb(context),1,Jsonb(derived),Jsonb(old),Jsonb(new))
        with db.transaction():
            db.execute('SET LOCAL ROLE admin_ops')
            first=db.execute('SELECT eval.register_execution_inputs(%s,%s,%s,%s,%s)',args).fetchone()[0]
            assert db.execute('SELECT eval.register_execution_inputs(%s,%s,%s,%s,%s)',args).fetchone()[0]==first
        db.execute('RESET ROLE')
        assert db.execute('SELECT payload FROM eval.case_pool WHERE case_id=%s AND case_version=1',(base['case_id'],)).fetchone()[0]==base
        assert db.execute("SELECT count(*) FROM ops.admin_action WHERE action='eval.execution_inputs' AND target_id=%s",(base['case_id'],)).fetchone()[0]==1
        fn='eval.register_execution_inputs(jsonb,integer,jsonb,jsonb,jsonb)'
        for role in ('rail_eval_runner','rail_agent_writer','review_writer'):
            assert not db.execute("SELECT has_function_privilege(%s,%s,'EXECUTE')",(role,fn)).fetchone()[0]
        for field,value in [('targets',[]),('answerable',False),('question','Forged question'),('set_role','development')]:
            damaged=derived | {field:value}
            with pytest.raises(psycopg.Error,match='sealed labels'):
                with db.transaction():
                    db.execute('SET LOCAL ROLE admin_ops')
                    db.execute('SELECT eval.register_execution_inputs(%s,%s,%s,%s,%s)',(Jsonb(context),1,Jsonb(damaged),Jsonb(old),Jsonb(new)))
        bad=deepcopy(new);bad['entries'][0]['artifact_sha256']='f'*64;register_artifact(db,bad)
        with pytest.raises(psycopg.Error,match='captured sources'):
            with db.transaction():
                db.execute('SET LOCAL ROLE admin_ops')
                db.execute('SELECT eval.register_execution_inputs(%s,%s,%s,%s,%s)',(Jsonb(context),1,Jsonb(derived | {'corpus_sha256':digest(bad)}),Jsonb(old),Jsonb(bad)))
        # Rebinding never hides earlier group exposure from the unchanged final validator.
        db.execute("SELECT eval.log_exposure(%s,1,'evaluation_run','prior',%s)",(base['case_id'],Jsonb(dict(actor_id=context['user_id'],config_sha256='a'*64,report_sha256=None))))
        from railway_engine.evaluation.checkpoint.freeze import build_manifest
        updated=suite | dict(cases=[derived],corpus=new)
        manifest=build_manifest(updated,model_identity={'profile':'hosted','model_id':'synthetic'},qualification_sha256='a'*64,capabilities={a['id']:{base['case_id']:False} for a in suite['arms']})
        with pytest.raises(psycopg.Error,match='prior system exposure'):
            with db.transaction():db.execute('SELECT eval._validate_freeze(%s)',(Jsonb(manifest),))
        db.rollback()
