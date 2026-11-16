"""D1: run against a uniquely created database on the shared Docker server."""
import sys
from pathlib import Path
import psycopg
import pytest
from psycopg.types.json import Jsonb
from copy import deepcopy
from uuid import uuid4

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from infra.containers.test_support import migrated_test_database

@pytest.fixture(scope="module")
def database_url():
    with migrated_test_database(None, "postgresql://postgres@127.0.0.1:55430/postgres") as url:
        yield url

def test_migration_and_least_privilege(database_url):
    with psycopg.connect(database_url) as db:
        assert db.execute("SELECT to_regprocedure('eval.import_truth(jsonb,uuid,uuid)') IS NOT NULL").fetchone()[0]
        for role in ("rail_agent_writer", "rail_prompt_builder", "rail_eval_runner"):
            assert not db.execute("SELECT has_function_privilege(%s,'eval.import_truth(jsonb,uuid,uuid)','EXECUTE')", (role,)).fetchone()[0]
        assert db.execute("SELECT has_function_privilege('review_writer','eval.import_truth(jsonb,uuid,uuid)','EXECUTE')").fetchone()[0]

def test_hash_parity(database_url):
    from psycopg.types.json import Jsonb
    from railway_engine.review import digest
    value = {"ű": "Österreich", "small": 0.00000001, "zero": -0.0, "array": [True, None]}
    with psycopg.connect(database_url) as db:
        assert db.execute("SELECT review.digest(%s)", (Jsonb(value),)).fetchone()[0] == digest(value)

def test_statistics_snapshot_uses_observation_memberships(database_url):
    import importlib.util,json
    root=Path(__file__).resolve().parents[3]
    spec=importlib.util.spec_from_file_location('eh_time_fixture',root/'db/tests/T/conftest.py')
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    with psycopg.connect(database_url) as db:
        fixture=module.Factory(db)
        edition,evidence,_=fixture.edition()
        fixture.publish(fixture.reading(edition),observations=[fixture.obs(evidence,'100.0000000000000001')])
        rid=str(db.execute('SELECT record_id FROM stats.observations_at(%s)',([fixture.series],)).fetchone()[0])
        corpus=db.execute('SELECT eval.snapshot(%s::uuid[])',([rid],)).fetchone()[0]
        assert len(corpus['entries'])==1
        assert json.loads(corpus['entries'][0]['content'])['value_num']=='100.0000000000000001'
        db.rollback()

def issue(db, *, set_role="development", case_id=None, group_id=None):
    import importlib.util
    root=Path(__file__).resolve().parents[3]
    spec=importlib.util.spec_from_file_location("eh_h_fixture",root / "db/tests/H/conftest.py")
    helpers=importlib.util.module_from_spec(spec); spec.loader.exec_module(helpers)
    pair=helpers.publish_pair(db)
    rid=pair["subject"]
    corpus=db.execute("SELECT eval.snapshot(%s::uuid[])",([rid],)).fetchone()[0]
    from railway_engine.evaluation.checkpoint.corpus import empty_state, build_drafts, export_bundle
    from railway_engine.review import digest
    state=empty_state()
    # Unit fixture registers in-memory manifests; real handoff uses R's Storage.
    for value in (corpus,state):
        sha=digest(value)
        db.execute("INSERT INTO raw.artifact(sha256,byte_count,media_type,storage_key,artifact_class,durability,source_id,retention_class) VALUES(%s,0,'application/json',%s,'trace_log','unique_derived',(SELECT id FROM raw.source LIMIT 1),'unique_derived') ON CONFLICT DO NOTHING",(sha,f"sha256/{sha[:2]}/{sha[2:4]}/{sha}"))
    drafts,_=build_drafts(corpus,state,[dict(case_id=case_id or uuid4().hex,category="statistics_lookup",record_ids=[rid],question="Synthetic practice value",language="en",set_role=set_role,evidence_family="synthetic")])
    owner=str(db.execute("SELECT id FROM app.user_account WHERE platform_role='admin'").fetchone()[0])
    actor=str(db.execute("SELECT id FROM app.user_account WHERE platform_role='reviewer'").fetchone()[0])
    workspace=str(db.execute("SELECT id FROM app.workspace WHERE slug='team'").fetchone()[0])
    if group_id: drafts[0]["group_id"]=group_id
    with db.transaction():
        db.execute("SET LOCAL ROLE review_writer")
        bundle=export_bundle(db,selection=dict(corpus=corpus,start_state=state,cases=drafts,actor_id=owner,workspace_id=workspace),assignee=actor)
    db.execute("RESET ROLE")
    truth=deepcopy(drafts[0]); e=corpus["entries"][0]
    truth.update(schema_version="railway-golden-case-v2",answerable=True,targets=[dict(id="value",kind="decimal",subject_id=rid,measure_id="synthetic",period="2023",value="12.50",unit="MIO_PKM",tolerance="0")],required_evidence=[dict(obligation="value",record_id=rid,passage_id=None,evidence_id=e["evidence_id"],locator=e["locator"])],acceptable_evidence=[],expected_effects=dict(allow_extra=False,changes=[]))
    from railway_engine.labelling.golden import make_return
    returned=make_return(bundle,{bundle["review_bundle"]["items"][0]["item_id"]:truth})
    return bundle,returned,actor,workspace

def test_atomic_idempotent_and_confirmation(database_url):
    from railway_engine.evaluation.checkpoint.intake import import_truth
    with psycopg.connect(database_url) as db:
        bundle,doc,actor,workspace=issue(db)
        with db.transaction():
            db.execute("SET LOCAL ROLE review_writer")
            receipt=import_truth(db,doc,actor_id=actor,workspace_id=workspace)
            assert receipt["truths_inserted"]==1
            assert import_truth(db,doc,actor_id=actor,workspace_id=workspace)["duplicate"]
        db.execute("RESET ROLE")
        saved=db.execute("SELECT payload FROM eval.case_pool WHERE case_id=%s",(doc["truths"][0]["truth"]["case_id"],)).fetchone()[0]
        assert saved["confirmed_by"]==actor
        assert saved["confirmed_at"]!=doc["truths"][0]["truth"]["confirmed_at"]
        changed=deepcopy(doc);changed["truths"][0]["truth"]["targets"][0]["value"]="99"
        with pytest.raises(psycopg.Error,match="divergent"):
            with db.transaction(): import_truth(db,changed,actor_id=actor,workspace_id=workspace)
        db.rollback()

def test_bad_second_row_rolls_back_all(database_url):
    from railway_engine.evaluation.checkpoint.intake import import_truth
    with psycopg.connect(database_url) as db:
        _,doc,actor,workspace=issue(db)
        bad=deepcopy(doc["labels"]["sessions"][0]["labels"][0]);bad.update(item_id=str(uuid4()),label="unsure",confirmation="unsure")
        doc["labels"]["sessions"][0]["labels"].append(bad)
        before=db.execute("SELECT count(*) FROM review.verdict").fetchone()[0]
        with pytest.raises(psycopg.Error,match="atomic intake rejected"):
            with db.transaction(): import_truth(db,doc,actor_id=actor,workspace_id=workspace)
        assert db.execute("SELECT count(*) FROM review.verdict").fetchone()[0]==before
        db.rollback()

def test_wrong_reviewer_and_immutable_pins(database_url):
    from railway_engine.evaluation.checkpoint.intake import import_truth
    with psycopg.connect(database_url) as db:
        _,doc,actor,workspace=issue(db)
        owner=str(db.execute("SELECT id FROM app.user_account WHERE platform_role='admin'").fetchone()[0])
        with pytest.raises(psycopg.Error,match="assignment"):
            with db.transaction(): import_truth(db,doc,actor_id=owner,workspace_id=workspace)
        doc["truths"][0]["truth"]["corpus_sha256"]="f"*64
        with pytest.raises(psycopg.Error,match="immutable"):
            with db.transaction(): import_truth(db,doc,actor_id=actor,workspace_id=workspace)
        db.rollback()

def test_concurrent_divergent_returns(database_url):
    from concurrent.futures import ThreadPoolExecutor
    from railway_engine.evaluation.checkpoint.intake import import_truth
    with psycopg.connect(database_url) as db:
        _,doc,actor,workspace=issue(db)
    other=deepcopy(doc);other["truths"][0]["truth"]["targets"][0]["value"]="99"
    def submit(value):
        try:
            with psycopg.connect(database_url) as db:
                db.execute("SET ROLE review_writer")
                import_truth(db,value,actor_id=actor,workspace_id=workspace)
            return "accepted"
        except psycopg.Error: return "rejected"
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(submit,[doc,other]))==["accepted","rejected"]

def test_legacy_registration_cannot_bypass_truth_intake(database_url):
    with psycopg.connect(database_url) as db:
        _,doc,actor,workspace=issue(db)
        owner=str(db.execute("SELECT id FROM app.user_account WHERE platform_role='admin'").fetchone()[0])
        with pytest.raises(psycopg.Error,match='v2'):
            with db.transaction():
                db.execute('SET LOCAL ROLE review_writer')
                db.execute('SELECT review.register_case(%s,%s,NULL)',(Jsonb(doc['truths'][0]['truth']),owner))
        db.rollback()

def test_changed_group_cannot_cross_sets(database_url):
    from railway_engine.evaluation.checkpoint.corpus import export_bundle
    with psycopg.connect(database_url) as db:
        bundle,doc,actor,workspace=issue(db)
        draft=deepcopy(bundle['review_bundle']['items'][0]['payload']['data'])
        draft.update(case_id=uuid4().hex,group_id='renamed-to-hide-shared-evidence',pool='golden_core',set_role='promotion_check')
        owner=str(db.execute("SELECT id FROM app.user_account WHERE platform_role='admin'").fetchone()[0])
        with pytest.raises(psycopg.Error,match='group|evidence'):
            with db.transaction():
                export_bundle(db,selection=dict(cases=[draft],corpus=bundle['corpus'],start_state=bundle['start_state'],actor_id=owner,workspace_id=workspace),assignee=actor)
        db.rollback()


def test_multi_issuance_return_is_atomic_and_keeps_old_issuance(database_url):
    from railway_engine.evaluation.checkpoint.intake import import_truth
    with psycopg.connect(database_url) as db:
        first, one, actor, workspace = issue(db)
        second, two, _, _ = issue(db)
        bad=deepcopy(two);bad['bundle_sha256']='f'*64
        before=db.execute('SELECT count(*) FROM eval.case_pool').fetchone()[0]
        with pytest.raises(psycopg.Error, match='unknown bundle'):
            with db.transaction(): import_truth(db,[one,bad],actor_id=actor,workspace_id=workspace)
        assert db.execute('SELECT count(*) FROM eval.case_pool').fetchone()[0]==before
        receipt=import_truth(db,[one,two],actor_id=actor,workspace_id=workspace)
        assert receipt['truths_inserted']==2
        assert import_truth(db,[one,two],actor_id=actor,workspace_id=workspace)['truths_inserted']==0
        for b in (first,second):
            assert db.execute('SELECT review.bundle_document(%s)',(b['review_bundle']['bundle_sha256'],)).fetchone()[0]==b['review_bundle']
        db.rollback()


def test_newer_issuance_rejects_superseded_returns_before_truth_and_rolls_back_batch(database_url):
    from railway_engine.evaluation.checkpoint.corpus import export_bundle
    from railway_engine.evaluation.checkpoint.intake import import_truth
    from railway_engine.labelling.golden import make_return
    with psycopg.connect(database_url) as db:
        old, returned, actor, workspace = issue(db)
        other, good, _, _ = issue(db)
        owner=str(db.execute("SELECT id FROM app.user_account WHERE platform_role='admin'").fetchone()[0])
        draft=deepcopy(old['review_bundle']['items'][0]['payload']['data'])
        draft.update(case_version=2, question='A repaired question')
        with db.transaction():
            db.execute('SET LOCAL ROLE review_writer')
            newer=export_bundle(db,selection=dict(cases=[draft],corpus=old['corpus'],start_state=old['start_state'],actor_id=owner,workspace_id=workspace),assignee=actor)
        db.execute('RESET ROLE')
        before=db.execute('SELECT count(*) FROM review.verdict').fetchone()[0]
        unsure=make_return(old,{},unsure={old['review_bundle']['items'][0]['item_id']:'Old page'})
        for stale in (returned, unsure):
            with pytest.raises(psycopg.Error, match='superseded'):
                with db.transaction():
                    db.execute('SET LOCAL ROLE review_writer')
                    import_truth(db,[good,stale],actor_id=actor,workspace_id=workspace)
            assert db.execute('SELECT count(*) FROM review.verdict').fetchone()[0]==before
        assert db.execute('SELECT review.bundle_document(%s)',(old['review_bundle']['bundle_sha256'],)).fetchone()[0]==old['review_bundle']
        assert not db.execute("SELECT has_function_privilege('review_writer','eval._import_truth_issued(jsonb,uuid,uuid)','EXECUTE')").fetchone()[0]
        # Current version is accepted; retry inserts no new truth.
        truth=deepcopy(returned['truths'][0]['truth']);truth.update(case_version=2,question=draft['question'])
        current=make_return(newer,{newer['review_bundle']['items'][0]['item_id']:truth})
        receipt=import_truth(db,[good,current],actor_id=actor,workspace_id=workspace)
        assert receipt['truths_inserted']==2
        assert import_truth(db,[good,current],actor_id=actor,workspace_id=workspace)['truths_inserted']==0
        db.rollback()
