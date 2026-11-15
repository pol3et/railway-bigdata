"""Gateway + real ledger; remote wire and R's frozen Storage port are test boundaries."""
from io import BytesIO
import hashlib
import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]

class FrozenStorage:
    """Temporary R stand-in; final acceptance must replace this fixture."""
    def __init__(self):
        self.files = {}
    def put(self, stream, metadata):
        data = stream.read()
        sha = hashlib.sha256(data).hexdigest()
        self.files[sha] = data
        return {'sha256':sha}
    def open(self, sha, context):
        return BytesIO(self.files[sha])

@pytest.fixture
def gateway(db, database, request_factory):
    assert (ROOT/'src/railway_engine/models/__init__.py').exists(), 'Missing model gateway'
    models = importlib.import_module('railway_engine.models')
    req = request_factory()
    calls = []
    def remote(profile, payload):
        calls.append(payload)
        return {'output':'synthetic reply', 'tool_call':None,
                'usage':{'input':100,'cached':0,'cache_write':0,'output':10,'reasoning':None},
                'provider_request_id':'synthetic', 'ttft':None}
    obj = models.Gateway(models.PostgresLedger(database), FrozenStorage(),
          models.load_settings(ROOT/'config/roles.yaml'),
          models.Profile('hosted','synthetic','synthetic','independent',
                         capabilities={'tool_calling':True,'named_tool_choice':True}),
          workspace_id=req['workspace_id'], source_id='test', transport=remote,
          evaluated_family='different')
    return obj, req['run_ref'], calls


def test_reused_response_does_not_repay(db, gateway):
    obj, ref, calls = gateway
    first = obj.complete('eval.case',[{'role':'user','content':'hello'}],None,None,None,ref,'batch')
    second = obj.complete('eval.case',[{'role':'user','content':'hello'}],None,None,None,ref,'batch')
    assert first['output'] == second['output'] == 'synthetic reply'
    assert first['cost']['settled'] == 130
    assert second['cost'] == {'reserved':0,'settled':0}
    assert second['reused_from'] == first['attempt_id']
    assert len(calls) == 1
    assert db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0] == 1


def test_failure_attempt_recorded_without_silent_fallback(db, gateway):
    obj, ref, calls = gateway
    def timeout(profile, payload):
        raise TimeoutError('synthetic')
    obj.transport = timeout
    with pytest.raises(TimeoutError):
        obj.complete('eval.case',[],None,None,None,ref,'batch')
    assert db.execute('SELECT status,role_label,model_profile FROM ops.model_call').fetchone() == ('timeout','eval.case','hosted')
    assert obj.room_left('eval.case')['reserved'] > 0


def test_provider_capacity_reserves_interactive_slot(db, gateway):
    obj, ref, _ = gateway
    # Qualification with only one slot cannot allow batch in service hours.
    obj.profile.capabilities['concurrency'] = 1
    with pytest.raises(obj.unavailable, match='capacity'):
        obj.complete('eval.case',[],None,None,None,ref,'batch')


def test_out_of_set_tool_is_rejected_but_paid(db, gateway):
    obj, ref, _ = gateway
    obj.transport = lambda p, q: {'tool_call':{'name':'unknown','arguments':{}},
         'usage':{'input':10,'cached':0,'cache_write':0,'output':1,'reasoning':None}}
    with pytest.raises(ValueError, match='tool'):
        obj.complete('eval.case',[],None,None,None,ref,'batch')
    assert db.execute('SELECT status FROM ops.model_call').fetchone()[0] == 'rejected'
    assert obj.room_left('eval.case')['known_spend'] == 13
