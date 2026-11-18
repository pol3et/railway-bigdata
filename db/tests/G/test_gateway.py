"""Gateway + real ledger; R's actual hash store; only remote wire is synthetic."""
import importlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]

@pytest.fixture
def gateway(db, database, request_factory, tmp_path):
    assert (ROOT/'src/railway_engine/models/__init__.py').exists(), 'Missing model gateway'
    models = importlib.import_module('railway_engine.models')
    req = request_factory()
    from railway_engine.storage import Storage
    marker = tmp_path/'README.md'
    marker.write_text('Synthetic isolated drive fixture; no live captures')
    raw_root = tmp_path/'raw'
    raw_root.mkdir()
    storage = Storage(raw_root,db,mount_marker=marker)
    source = str(db.execute("INSERT INTO raw.source(source_key,publisher_label,kind) VALUES ('g-models','Synthetic G models','document') RETURNING id").fetchone()[0])
    calls = []
    def remote(profile, payload):
        calls.append(payload)
        return {'output':'synthetic reply', 'tool_call':None,
                'usage':{'input':100,'cached':0,'cache_write':0,'output':10,'reasoning':None},
                'provider_request_id':'synthetic', 'ttft':None}
    obj = models.Gateway(models.PostgresLedger(database), storage,
          models.load_settings(ROOT/'config/roles.yaml'),
          models.Profile('hosted','synthetic','synthetic','independent',
                         capabilities={'tool_calling':True,'named_tool_choice':True,'concurrency':2,'input_token_upper_bound':32768}),
          workspace_id=req['workspace_id'], source_id=source, transport=remote,
          evaluated_family='different')
    return obj, req['run_ref'], calls


def test_reused_response_does_not_repay(db, gateway, request_factory):
    obj, ref, calls = gateway
    first = obj.complete('eval.case',[{'role':'user','content':'hello'}],None,None,None,ref,'batch',reuse=True)
    second = obj.complete('eval.case',[{'role':'user','content':'hello'}],None,None,None,ref,'batch',reuse=True)
    assert first['output'] == second['output'] == 'synthetic reply'
    assert first['cost']['settled'] == 130
    assert second['cost'] == {'reserved':0,'settled':0}
    assert second['reused_from'] == first['attempt_id']
    assert len(calls) == 1
    assert db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0] == 1
    # A new logical step or job is a new paid request, even with identical text.
    for new_ref in (dict(ref, step='another-step'), request_factory()['run_ref']):
        fresh = obj.complete('eval.case',[{'role':'user','content':'hello'}],None,None,None,new_ref,'batch',reuse=True)
        assert fresh['cost']['settled'] == 130
        assert fresh['attempt_id'] != first['attempt_id']
    assert len(calls) == 3
    assert db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0] == 3


def test_failure_attempt_recorded_without_silent_fallback(db, gateway):
    obj, ref, calls = gateway
    def timeout(profile, payload):
        raise TimeoutError('synthetic')
    obj.transport = timeout
    with pytest.raises(TimeoutError):
        obj.complete('eval.case',[],None,None,None,ref,'batch')
    assert db.execute('SELECT status,role_label,model_profile FROM ops.model_call').fetchone() == ('timeout','eval.case','hosted')
    assert obj.ledger.room_left(obj.workspace_id, 'eval.case', obj.profile.name)['reserved'] > 0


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
    assert obj.ledger.room_left(obj.workspace_id, 'eval.case', obj.profile.name)['known_spend'] == 13


def test_unknown_input_bound_blocks_remote_call(db, gateway):
    obj, ref, calls = gateway
    obj.profile.capabilities.pop('input_token_upper_bound',None)
    with pytest.raises(obj.unavailable, match='token upper bound'):
        obj.complete('eval.case',[],None,None,None,ref,'batch')
    assert calls == []


def test_returned_usage_survives_invalid_tool_json(db, gateway):
    from railway_engine.models.transport import normalize_response
    obj, ref, _ = gateway
    obj.transport = lambda p,q: normalize_response(p, {'choices':[{'message':{'tool_calls':[
        {'function':{'name':'x','arguments':'malformed'}}]}}],
        'usage':{'prompt_tokens':10,'completion_tokens':1,'prompt_tokens_details':{'cached_tokens':0},'cache_write_tokens':0}})
    with pytest.raises(ValueError):
        obj.complete('eval.case',[],None,None,None,ref,'batch')
    assert obj.ledger.room_left(obj.workspace_id, 'eval.case', obj.profile.name)['known_spend'] == 13


def test_bootstrap_qualification_does_not_infer_success(models=None):
    # A qualification run can record null capabilities without a live endpoint.
    from railway_engine.models import Profile, qualify
    result = qualify(Profile('hosted','unconfigured','unconfigured',None))
    assert all(v is None for v in result['outcomes'].values())


def test_shared_provider_capacity_across_roles(gateway):
    obj, _, _ = gateway
    with obj.ledger.capacity(obj.profile,obj.settings.role('judge')):
        with pytest.raises(obj.unavailable, match='capacity'):
            with obj.ledger.capacity(obj.profile,obj.settings.role('triage')):
                pytest.fail('batch occupied reserved interactive slot')
        with obj.ledger.capacity(obj.profile,obj.settings.role('analyst')):
            with pytest.raises(obj.unavailable, match='capacity'):
                with obj.ledger.capacity(obj.profile,obj.settings.role('final')):
                    pytest.fail('provider oversubscribed')


def test_health_probe_on_start_and_active_interval(gateway):
    obj, ref, calls = gateway
    obj.transport.list_models = lambda profile: ['synthetic']
    assert obj.probe_health(ref,now=0)['ok'] is True
    assert calls[0]['max_tokens'] == 1
    assert obj.probe_health(ref,now=30) is None
    assert obj.probe_health(ref,now=60)['ok'] is True
    assert len(calls) == 2  # health probes may not reuse a cached answer


def test_empty_provider_response_not_cached_as_success(db, gateway):
    from railway_engine.models.transport import normalize_response
    obj,ref,_ = gateway
    obj.transport = lambda p,q: normalize_response(p,{})
    with pytest.raises(ValueError,match='empty'):
        obj.complete('eval.case',[],None,None,None,ref,'batch')
    assert db.execute('SELECT status FROM ops.model_call').fetchone()[0] == 'rejected'


def test_gateway_qualification_probe_uses_ledger(db, gateway):
    from railway_engine.models.qualification import GatewayProbe, qualify
    obj,ref,_ = gateway
    def transport(profile,payload):
        if 'tool_choice' in payload:
            name=payload['tool_choice']['function']['name']
            arguments=dict(skill_id='statistics',second_choice=None,lookups=[]) if name=='route_decision' else {'ok':True}
            return {'tool_call':{'name':name,'arguments':arguments},
                    'usage':None}
        return {'output':'{"ok":true}','usage':None}
    obj.transport = transport
    record = qualify(obj.profile,GatewayProbe(obj,ref))
    assert record['outcomes']['forced_final'] is True
    assert record['outcomes']['forced_route'] is True
    assert record['outcomes']['json_schema'] is True
    assert record['outcomes']['image_input'] is None
    assert db.execute('SELECT count(*) FROM ops.model_call').fetchone()[0] >= 6


def test_qualification_update_registers_exact_record(db, gateway):
    from railway_engine.models import qualify
    obj,ref,_ = gateway
    record = qualify(obj.profile)
    record['outcomes']['tool_calling'] = True
    record['outcomes']['named_tool_choice'] = True
    sha = obj.install_qualification(record,ref)
    assert obj.profile.capability_record_sha == sha
    assert db.execute('SELECT artifact_class FROM raw.artifact WHERE sha256=%s',(sha,)).fetchone()[0] == 'model_response'
    with pytest.raises(ValueError,match='identity'):
        obj.install_qualification(dict(record,model_id='other-model'),ref)


@pytest.mark.parametrize('profile', ['hosted', 'course'])
def test_room_left_is_closed_and_profile_specific(gateway, profile):
    import json
    from jsonschema import Draft202012Validator
    obj, _, _ = gateway
    obj.profile.name = profile
    room = obj.room_left('judge')
    schema = json.loads((ROOT/'contracts/schema/model.schema.json').read_text())['$defs']['RoomLeft']
    Draft202012Validator(schema).validate(room)
    assert set(room) == {'money_left', 'calls_left_today', 'state'}
    assert room['money_left'] == (5_000_000 if profile == 'hosted' else None)
    assert room['calls_left_today'] > 0
    assert room['state'] == 'normal'
