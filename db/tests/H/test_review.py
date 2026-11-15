"""Catch unsafe acceptance, stale intake, payload substitution and held-out leakage."""
import copy
import json
from uuid import uuid4
import psycopg
from psycopg.types.json import Jsonb
import pytest


def item(review, pair):
    api, _ = review
    return api.create_item('match.contract_implements_project',pair['payload'],subject_record_id=pair['subject'])


def bundle(review, pair, **kw):
    api, reviewer = review
    iid = item(review,pair)
    return api.bundle([iid],assignee=reviewer,mode='blind',**kw)


def returned(b, label='no', revision=1, confirmed=True):
    return dict(schema_version='railway-label-return-v1',bundle_sha256=b['bundle_sha256'],labeller=b['assignee'],exported_utc='2026-11-17T12:00:00Z',sessions=[dict(kind=b['items'][0]['payload']['kind'],input_sha256=b['bundle_sha256'],labels=[dict(item_id=b['items'][0]['item_id'],revision=revision,label=label,unsure_reason=None,related_kind=None,note='Synthetic review',evidence_opened=[],time_spent_ms=1200,blind=b['mode']=='blind',confirmation='correct',human_confirmed=confirmed)])],conflicts=[])


def intake(review,b,**kw):
    api,user = review
    return api.as_actor(user).import_return(returned(b,**kw))


def test_proposal_with_bands_off_stays_undecided(review,pair,db):
    api,_=review
    iid=item(review,pair)
    result=api.propose_identifier(iid)
    assert result['label']=='yes' and result['probability'] is None
    assert db.execute('SELECT count(*) FROM review.decision').fetchone()[0]==0
    assert db.execute('SELECT status FROM fact.link_status_at(clock_timestamp()) WHERE assertion_id=%s',(pair['subject'],)).fetchone()[0]=='undecided'


@pytest.mark.parametrize('field,value',[('scheme','other'),('namespace','other'),('value','synthetic-1'),('assignment_status','disputed')])
def test_identifier_proposes_only_compatible_exact_ids(review,pair,db,field,value):
    # Different current identifiers must not match even when the visible names do.
    # T publishes an additional reading with corrected identifier below, never mutates a canonical row.
    api,_=review
    iid=item(review,pair)
    assert api.compare_identifiers([dict(scheme='action',namespace='EU',value='SYNTHETIC-1',assignment_status='verified')],
        [dict(dict(scheme='action',namespace='EU',value='SYNTHETIC-1',assignment_status='verified'),**{field:value})]) is False
    assert api.propose_identifier(iid)['label']=='yes'


def test_no_contract_link_then_reversal_appends(review,pair,db):
    b=bundle(review,pair)
    assert intake(review,b)['accepted']==1
    first=db.execute('SELECT id FROM review.decision').fetchone()[0]
    assert db.execute('SELECT status FROM fact.link_status_at(clock_timestamp()) WHERE assertion_id=%s',(pair['subject'],)).fetchone()[0]=='rejected'
    assert intake(review,b,label='yes',revision=2)['accepted']==1
    rows=db.execute('SELECT basis,reverses_decision_id,effect_record_id FROM review.decision ORDER BY decided_at,id').fetchall()
    assert len(rows)==2 and rows[1]==('reversal',first, __import__('uuid').UUID(pair['subject']))
    assert db.execute('SELECT count(*) FROM fact.assertion').fetchone()[0]==1
    assert db.execute('SELECT usable_for_cost_or_outcome_verdict FROM agent_v.assertions WHERE id=%s',(pair['subject'],)).fetchone()[0] is True


def test_bundle_reimport_noop(review,pair,db):
    b=bundle(review,pair)
    assert intake(review,b)['accepted']==1
    assert intake(review,b)['duplicate'] is True
    assert db.execute('SELECT count(*) FROM review.verdict').fetchone()[0]==1
    assert db.execute('SELECT count(*) FROM review.decision').fetchone()[0]==1


def test_changed_bundle_hash_rejected(review,pair):
    api,user=review
    b=bundle(review,pair)
    r=returned(b); r['bundle_sha256']='f'*64
    with pytest.raises(ValueError,match='issued bundle'):
        api.as_actor(user).import_return(r)
    changed=copy.deepcopy(b); changed['items'][0]['payload']['data']['subject_label']='changed'
    with pytest.raises(ValueError,match='hash'):
        api.verify_bundle(changed)


def test_prompt_builder_cannot_read_heldout(db):
    db.execute('SET LOCAL ROLE rail_prompt_builder')
    assert db.execute('SELECT * FROM eval.dev_cases').fetchall()==[]
    with pytest.raises(psycopg.errors.InsufficientPrivilege),db.transaction():
        db.execute('SELECT * FROM eval.case_pool')
    with pytest.raises(psycopg.errors.InsufficientPrivilege),db.transaction():
        db.execute('SELECT * FROM review.item')


def test_exposed_dev_case_cannot_become_gold(review):
    api,_=review
    c=case_payload()
    api.register_case(c)
    api.expose_case(c['case_id'],1,'prompt_manifest','synthetic-prompt')
    c.update(pool='golden_core',case_version=2,frozen_version='test-1')
    with pytest.raises((ValueError,psycopg.Error),match='expos'):
        api.register_case(c)


def test_human_confirmation_required(review,pair,db):
    b=bundle(review,pair)
    report=intake(review,b,confirmed=False)
    assert report['rejected']==1 and report['accepted']==0
    assert db.execute('SELECT count(*) FROM review.decision').fetchone()[0]==0


@pytest.mark.parametrize('label,status',[('unsure','unsure'),('partial','partial')])
def test_uncertain_labels_never_become_numeric_links(review,pair,db,label,status):
    api,user=review
    if label=='partial':
        # Contract links have no partial option: keep their label space closed.
        b=bundle(review,pair)
        assert intake(review,b,label=label)['rejected']==1
        return
    b=bundle(review,pair)
    assert intake(review,b,label=label)['accepted']==1
    assert db.execute('SELECT status,usable_in_numbers FROM agent_v.assertions WHERE id=%s',(pair['subject'],)).fetchone()==(status,False)


def test_bad_rows_counted_and_revision_conflicts_are_not_overwritten(review,pair,db):
    b=bundle(review,pair)
    assert intake(review,b)['accepted']==1
    result=intake(review,b,label='yes')
    assert result['conflicting']==1 and result['accepted']==0
    assert db.execute('SELECT label FROM review.decision').fetchone()[0]=='no'
    r=returned(b,revision=2); r['sessions'][0]['labels'][0]['item_id']=str(uuid4())
    assert review[0].as_actor(review[1]).import_return(r)['rejected']==1


def test_assignment_and_blind_mode_enforced(review,pair):
    api,_=review
    b=bundle(review,pair)
    with pytest.raises(ValueError,match='assignment'):
        api.import_return(returned(b))
    r=returned(b); r['sessions'][0]['labels'][0]['blind']=False
    assert api.as_actor(review[1]).import_return(r)['rejected']==1


def test_disagreeing_reviewers_create_adjudication(review,pair,db):
    api,user=review
    b=bundle(review,pair)
    assert intake(review,b)['accepted']==1
    other=str(db.execute("INSERT INTO app.user_account(display_name,platform_role) VALUES ('Synthetic second','reviewer') RETURNING id").fetchone()[0])
    second=api.bundle([b['items'][0]['item_id']],assignee=other,mode='blind')
    result=api.as_actor(other).import_return(returned(second,label='yes'))
    assert result['conflicting']==1
    assert db.execute('SELECT count(*) FROM review.decision').fetchone()[0]==1
    assert db.execute("SELECT count(*) FROM review.item WHERE subject_refs ? 'adjudication_of'").fetchone()[0]==1


def test_demand_item_uses_final_signal_and_is_idempotent(review,pair,db):
    api,_=review
    iid=api.request_review(pair['subject'])
    assert api.request_review(pair['subject'])==iid
    assert db.execute('SELECT origin,priority,subject_refs->>\'signal\' FROM review.item WHERE id=%s',(iid,)).fetchone()==('demand',100,'data.link_unreviewed')


def test_review_role_cannot_bypass_writers(review,pair,db):
    item(review,pair)
    db.execute('SET LOCAL ROLE review_writer')
    with pytest.raises(psycopg.errors.InsufficientPrivilege),db.transaction():
        db.execute("INSERT INTO review.decision(item_id,basis,label,decided_by_user_id) SELECT id,'human','yes',(SELECT id FROM app.user_account LIMIT 1) FROM review.item")
    with pytest.raises(psycopg.errors.InsufficientPrivilege),db.transaction():
        db.execute('UPDATE review.item SET priority=0')


def case_payload():
    from pathlib import Path
    examples=json.loads((Path(__file__).resolve().parents[3]/'contracts/examples/manifest.json').read_text())['examples']
    c=copy.deepcopy(next(x['instance'] for x in examples if x['schema']=='schema/golden-case.schema.json' and x['valid']))
    c.update(case_id='synthetic-'+uuid4().hex,pool='dev',case_version=1,frozen_version=None,human_confirmed=False,confirmed_by=None,confirmed_at=None)
    return c


def test_gold_requires_persisted_verdict_not_self_claimed_confirmation(review):
    api,user=review
    c=case_payload(); c.update(pool='golden_core',frozen_version='test-1',human_confirmed=True,confirmed_by=user,confirmed_at='2026-11-17T12:00:00Z')
    with pytest.raises((ValueError,psycopg.Error),match='verdict|confirmation'):
        api.register_case(c)
