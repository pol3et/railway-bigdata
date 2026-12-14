"""Country and period edits retain an approved bar chart and exact replay."""
from railway_engine.runtime.routing.service import selected_chart
from railway_engine.widgets.versions import apply_patches, spec_hash
from tests.engine.TE.conftest import db, ctx
from .chart_followup_support import saved_bar, followup


def test_bar_country_addition_then_period_filter_preserves_presentation_and_values(db, ctx, monkeypatch):
    _, _, live, before, _ = saved_bar(db,ctx)
    added = followup(db,live,before,monkeypatch)
    assert selected_chart(added)['countries']==['CZ','DE']
    filtered = followup(db,live,added,monkeypatch,period=True)
    chart = selected_chart(filtered)
    assert chart['countries']==['CZ','DE'] and chart['preset']=='bar'
    assert (chart['period_from'],chart['period_to'])==('2017','2018')
    actual = {(r['values']['geo'],r['values']['period']):r['values']['value'] for r in filtered['execution']['table']}
    assert actual=={('CZ','2017'):'101',('CZ','2018'):'102',('DE','2017'):'201',('DE','2018'):'202'}
    for old,new in ((before,added),(added,filtered)):
        assert spec_hash(apply_patches(old['spec'],new['version']['operations']))==new['version']['spec_hash']
        assert spec_hash(apply_patches(new['spec'],new['version']['inverse_operations']))==old['version']['spec_hash']
