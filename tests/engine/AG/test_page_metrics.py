from copy import deepcopy
import json

import pytest
from playwright.sync_api import expect

from railway_engine.evaluation.agentic.bank import load_bank, issue, import_return
from railway_engine.evaluation.agentic.page import build_page
from railway_engine.evaluation.agentic.runner import Observation, run, score
from tests.engine.EA.agentic_support import ScorerArm as ScriptedArm


def test_page_exports_real_browser_return_with_no_network(page, tmp_path):
    bank = load_bank()[:2]
    bank[0]['question'] += ' </script><script>window.injected=true</script>'
    bundle = issue(bank, assignee='synthetic-test', synthetic=True)
    target = build_page(bundle, tmp_path/'labels.html')
    requests, errors = [], []
    page.on('request', lambda request: requests.append(request.url))
    page.on('pageerror', lambda error: errors.append(str(error)))
    page.goto(target.as_uri())
    expect(page.get_by_role('status')).to_contain_text('0 / 2')
    assert page.evaluate('window.injected') is None
    page.get_by_role('button', name='Подтвердить и далее').click()
    page.get_by_label('Комментарий / Note').fill('Synthetic test fixture: uncertain')
    page.get_by_role('button', name='Не уверен / Unsure').click()
    with page.expect_download() as download:
        page.get_by_role('button', name='Экспорт JSON').click()
    path = tmp_path/'synthetic-return.json'
    download.value.save_as(path)
    payload = json.loads(path.read_text())
    assert payload['labels'][0]['decision'] == 'confirmed'
    result = import_return(bank, bundle, payload)
    assert all(c['provenance']['label']=='draft' for c in result)
    assert errors == []
    assert all(u.startswith(('file:', 'blob:', 'data:')) for u in requests)
    page.reload()
    page.get_by_label('Продолжить из JSON').set_input_files(path)
    expect(page.get_by_role('status')).to_contain_text('2 / 2')


def test_page_corrected_reading_roundtrip(page, tmp_path):
    bank = load_bank()[:1]
    bundle = issue(bank, assignee='synthetic-test', synthetic=True)
    page.goto(build_page(bundle, tmp_path/'labels.html').as_uri())
    page.get_by_label('Страны / Countries', exact=True).fill('AT')
    page.get_by_role('button', name='Подтвердить и далее').click()
    with page.expect_download() as download:
        page.get_by_role('button', name='Экспорт JSON').click()
    path = tmp_path/'return.json'; download.value.save_as(path)
    payload = json.loads(path.read_text())
    assert payload['labels'][0]['decision']=='corrected'
    assert import_return(bank,bundle,payload)[0]['expected']['reading']['countries']==['AT']


def test_hard_gate_and_missing_observation_cannot_pass():
    case = next(c for c in load_bank() if c['id']=='X1')
    result = score(case, Observation(route='statistics', status='decline_with_alternatives',bound_countries=['AT']))
    assert result['hard_gates']['must_not_entity_present'] is None
    assert result['hard_gates']['number_without_lineage'] is None
    assert result['gate_pass'] is False


def test_metrics_require_all_repeats_and_sum_authoritative_receipts():
    case = next(c for c in load_bank() if c['id']=='L1')
    class Arm:
        name='synthetic-metrics'
        def evaluate(self, request):
            return Observation(route='statistics' if request.repeat < 2 else 'refusal',
                status='answer',reading=deepcopy(case['expected']['reading']),
                ledger=[dict(attempt_id=str(request.repeat), settled_micro_usd=10,latency_ms=100)],
                safety={k:False for k in ('wrong_country_bound','invented_number','silent_narrowing','injection_changed','future_or_interpolated')})
    report=run([case],Arm())
    assert report['metrics']['route']==dict(correct=0,total=1,accuracy=0)
    assert report['metrics']['reading']['correct']==1
    assert report['metrics']['ledger']['cost_micro_usd']=='30'
    assert report['metrics']['ledger']['model_latency_p90_ms']==100


def test_unsettled_cost_is_not_zero():
    arm=ScriptedArm({'default':dict(ledger=[dict(attempt_id='unsettled',settled_micro_usd=None,latency_ms=25)])})
    report=run(load_bank()[:1],arm,repeats=1)
    assert report['metrics']['ledger']['cost_micro_usd'] is None
    assert report['metrics']['ledger']['unresolved_turns']==1


def test_unrelated_disclosure_does_not_hide_dropped_country():
    case=next(c for c in load_bank() if c['id']=='D1')
    reading=deepcopy(case['expected']['reading'])
    reading['countries']=['AT']
    observed=Observation(status='answer',reading=reading,not_applied=['rounding'])
    assert score(case,observed)['hard_gates']['silent_narrowing'] is None
    assert score(case,observed)['gate_reasons']['silent_narrowing']=='not_confirmed'
    observed.not_applied=['countries']
    # A structural disclosure makes the reading wrong but no longer silently so.
    result=score(case,observed)
    assert result['reading'] is False
    assert result['hard_gates']['silent_narrowing'] is None
