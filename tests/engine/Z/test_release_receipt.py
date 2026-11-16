"""Receipt regressions: a fabricated green must fail these independent assertions."""
from copy import deepcopy
import importlib
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'integration/checkpoint'))


@pytest.fixture
def receipt():
    assert importlib.util.find_spec('release_receipt'), 'release receipt is not implemented'
    return importlib.import_module('release_receipt')


@pytest.fixture
def evidence(tmp_path, receipt):
    proof = tmp_path / 'proof.json'
    proof.write_text('{"checked":true}')
    artifact = receipt.artifact(proof)
    manifest = dict(schema_version=1, head='a'*40, harness_head='b'*40,
                    contract_digest='c'*64, migration_manifest_sha256='d'*64,
                    capture_manifest_sha256='e'*64, image_ids={'runtime':'sha256:'+'f'*64,'web':'sha256:'+'1'*64},
                    profile_identity_sha256='2'*64, project='b-release',
                    started_at='2026-11-16T10:00:00+00:00', finished_at='2026-11-16T10:01:00+00:00',
                    expected_scopes=['Z','contracts','bindings'], preflight_errors=[],
                    ledger=dict(settled_micro_usd=100, reserved_micro_usd=0, unresolved_attempts=0),
                    page_qualification={'status':'blocked','reason':'not available'})
    checks = [dict(scope=scope, head=manifest['head'], harness_head=manifest['harness_head'],
                   argv=['test'], exit_code=0, status='pass', collected=1, passed=1, failed=0, skipped=0,
                   log_path=artifact['path'], log_sha256=artifact['sha256']) for scope in manifest['expected_scopes']]
    cases = [dict(case, status='pass', terminal=True, artifacts=[artifact], reason='checked',
                  head=manifest['head'], harness_head=manifest['harness_head']) for case in receipt.inventory()['cases']]
    for case in cases:
        if case['id'] in ('audit','project'):
            case.update(status='blocked',reason='upstream unavailable')
    return manifest, checks, cases


def test_normal_three_totals(receipt, evidence):
    result = receipt.make_receipt(*evidence)
    assert result['demo_gate'] == 'pass'
    assert result['counts']['evidence_paths'] == {'passed':1,'total':3}
    assert result['counts']['answerable_tasks'] == {'passed':3,'total':5}
    assert result['counts']['live_behaviour'] == {'passed':8,'total':10}
    assert result['counts']['scripted_behaviour'] == {'passed':3,'total':3}
    assert not result['design_floor_met']


def test_empty_input_cannot_pass(receipt, evidence):
    manifest, _, _ = evidence
    result = receipt.make_receipt(manifest, [], [])
    assert result['demo_gate'] == 'blocked'
    assert result['counts']['answerable_tasks']['total'] == 5
    with pytest.raises(ValueError, match='inventory'):
        receipt.validate_inventory({'cases':[], 'evidence_paths':[], 'tasks':[]})


@pytest.mark.parametrize('damage',['file','hash','terminal'])
def test_missing_proof_blocks_without_shrinking_denominator(receipt, evidence, damage):
    manifest, checks, cases = evidence
    comparison = cases[0]
    if damage == 'file': Path(comparison['artifacts'][0]['path']).unlink()
    elif damage == 'hash': comparison['artifacts']=[dict(comparison['artifacts'][0],sha256='0'*64)]
    else: comparison['terminal']=False
    result=receipt.make_receipt(manifest,checks,cases)
    assert result['demo_gate']=='blocked'
    assert result['counts']['answerable_tasks']['total']==5


def test_duplicate_case_rejected_path_counted_once(receipt,evidence):
    manifest,checks,cases=evidence
    with pytest.raises(ValueError,match='duplicate'):
        receipt.make_receipt(manifest,checks,cases+[deepcopy(cases[0])])
    assert receipt.make_receipt(manifest,checks,cases)['counts']['evidence_paths']['passed']==1


@pytest.mark.parametrize('change',[{'transport':'scripted'}, {'status':'blocked'}, {'answerable':False}])
def test_scripted_blocked_or_refusal_cannot_complete_task(receipt,evidence,change):
    manifest,checks,cases=evidence
    cases[0].update(change)
    result=receipt.make_receipt(manifest,checks,cases)
    assert result['counts']['answerable_tasks']['passed']==2
    assert result['demo_gate']!='pass'


def test_partial_and_refusal_only_count_behaviour(receipt,evidence):
    manifest,checks,cases=evidence
    cases=[c for c in cases if c['id'] in ('partial','refusal')]
    result=receipt.make_receipt(manifest,checks,cases)
    assert result['counts']['live_behaviour']['passed']==2
    assert result['counts']['answerable_tasks']['passed']==0
    assert result['counts']['evidence_paths']['passed']==0


@pytest.mark.parametrize('code',[1,5,-15])
def test_failed_child_never_hidden_by_done_text(receipt,evidence,code):
    manifest,checks,cases=evidence
    checks[0].update(exit_code=code,status='pass')
    assert receipt.make_receipt(manifest,checks,cases)['demo_gate']=='fail'


@pytest.mark.parametrize('damage',['scope','duplicate','head','harness','media'])
def test_packaging_refuses_incomplete_or_mixed_records(receipt,evidence,damage):
    manifest,checks,cases=evidence
    if damage=='scope': checks.pop()
    elif damage=='duplicate': checks.append(deepcopy(checks[0]))
    elif damage=='head': cases[0]['head']='9'*40
    elif damage=='harness': checks[0]['harness_head']='9'*40
    else: cases[0]['artifacts'].append({'path':'/absent/screenshot.png','sha256':'a'*64})
    assert receipt.make_receipt(manifest,checks,cases)['demo_gate']!='pass'


@pytest.mark.parametrize('ledger',[
    {'settled_micro_usd':None,'reserved_micro_usd':200000,'unresolved_attempts':1},
    {'settled_micro_usd':100,'reserved_micro_usd':100,'unresolved_attempts':1},
    {'settled_micro_usd':200001,'reserved_micro_usd':0,'unresolved_attempts':0},
])
def test_unknown_spend_does_not_become_free(receipt,evidence,ledger):
    manifest,checks,cases=evidence;manifest['ledger']=ledger
    result=receipt.make_receipt(manifest,checks,cases)
    assert result['demo_gate']!='pass'
    assert result['manifest']['ledger']==ledger


def test_atomic_human_and_machine_receipts_agree(receipt,evidence,tmp_path):
    result=receipt.make_receipt(*evidence)
    receipt.write_receipt(tmp_path,result)
    import json
    assert json.loads((tmp_path/'receipt.json').read_text())==result
    assert '8/10' in (tmp_path/'RECEIPT.md').read_text()
    assert '1/3' in (tmp_path/'RECEIPT.md').read_text()
    assert not list(tmp_path.glob('*.tmp'))
