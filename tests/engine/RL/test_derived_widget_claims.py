"""QA027's recorded summary must bind each claim to its displayed measure."""
import asyncio
from copy import deepcopy
from decimal import Decimal

import pytest

from railway_engine.calculations import CalculationError
from .test_coverage_regressions import scripted
from .test_held_values import CASES, replay


def test_qa027_every_claim_has_its_own_display_measure(db, ctx, monkeypatch, scripted):
    case = CASES['QA027']
    events, live, ports, obs = replay(db, ctx, monkeypatch, case, [case['plans'][0]['ask']])
    assert events[-1]['data']['finish_reason']=='answered', obs['compile_attempts']
    answer = next(e['data'] for e in events if e['type']=='data-answer')
    fulls = [asyncio.run(ports.widget(live, e['data']['widget_id'], None)) for e in events if e['type']=='data-widget']
    assert len(answer['claims'])==2
    expected = {'difference': Decimal('-378'), 'percent_change': Decimal('-0.723168165296')}
    for claim in answer['claims']:
        ref = claim['value_refs'][0]
        linked = [w for w in fulls if w['spec']['sources'][0]['handle']==ref['handle']]
        assert linked
        for widget in linked:
            row = next(r for r in widget['presentation']['render_tables']['main'] if r['row_id']==ref['row_id'])
            assert row['values']['_vw_column']==ref['column']
            assert Decimal(row['values']['_vw_y'])==expected[ref['column']]
            assert Decimal(row['values']['_vw_display'])==expected[ref['column']]
            assert widget['spec']['view']['slots']['y']==ref['column']
            assert row['values']['_vw_unit']==('percent' if ref['column']=='percent_change' else 'THS_T')
            notes=widget['presentation']['render_tables']['annotations']
            expected_text='-0.7 percent' if ref['column']=='percent_change' else '-378 thousand tonnes'
            assert any(expected_text in note['values'].get('_vw_text','') for note in notes)
    from railway_engine.runtime.loop.publication import check_claim_widgets
    check_claim_widgets(answer, fulls)
    for field, value in [('_vw_y','999'), ('_vw_display','999'), ('_vw_unit','percent')]:
        damaged = deepcopy(fulls)
        damaged[0]['presentation']['render_tables']['main'][0]['values'][field]=value
        with pytest.raises(CalculationError) as caught:
            check_claim_widgets(answer, damaged)
        assert caught.value.code == 'CHECK_FAILED:widget_claim:value_mismatch'
    swapped=deepcopy(answer)
    swapped['claims'][1]['value_refs'][0]['handle']=swapped['claims'][0]['value_refs'][0]['handle']
    with pytest.raises(CalculationError) as caught:
        check_claim_widgets(swapped, fulls)
    assert caught.value.code == 'CHECK_FAILED:widget_claim:value_mismatch'
