from dataclasses import replace

from .test_gateway import gateway


def test_effort_changes_replay_identity_and_is_recorded_without_key(db,gateway):
    obj,ref,calls=gateway
    assert hasattr(obj.profile,'reasoning_effort'), 'Profile effort missing'
    obj.profile.adapter='responses'
    obj.profile.api_key='dummy-must-not-be-in-ledger'
    obj.profile.reasoning_effort='low'
    first=obj.complete('eval.case',[],None,None,None,ref,'batch',reuse=True)
    obj.profile.reasoning_effort='medium'
    second=obj.complete('eval.case',[],None,None,None,ref,'batch',reuse=True)
    assert len(calls)==2 and first['attempt_id']!=second['attempt_id']
    requests=db.execute("SELECT params FROM ops.admin_action WHERE action='model_attempt_started' ORDER BY at").fetchall()
    assert [r[0]['reasoning_effort'] for r in requests]==['low','medium']
    assert 'dummy-must-not-be-in-ledger' not in str(requests)
