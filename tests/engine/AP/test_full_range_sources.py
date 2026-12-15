"""Full range resolves independently for native definitions with different spans."""
from railway_engine.catalogue.service import Catalogue

from railway_engine.ask.compile import compile_ask
from .fixtures import ask, snapshot


def test_full_range_does_not_apply_first_definition_span_to_second():
    data = snapshot()
    value = ask()
    value.update(measures=[{'metric': m, 'from': {'context': 'fixture'}}
        for m in ('rail.passengers', 'rail.passenger_km')],
        geos=[{'id': 'HU', 'from': {'context': 'fixture'}}],
        period={'anchor': 'full_range', 'origin': {'default': 'period.full_range'}},
        steps=[], outputs=[{'show': 'series', 'source': 0}, {'show': 'series', 'source': 1}])
    # Literal different spans, retaining all source cells within each span.
    catalogue = Catalogue(data)
    ids = {s['id'] for s in catalogue._series(catalogue._binding('eurostat.rail_pa_total.mio_pkm'))}
    data['observations'] = [o for o in data['observations']
        if o['series_id'] not in ids or '2012' <= o['period_key'] <= '2014']
    pipeline = compile_ask(value, data, question='all available years',
        trusted_context={'fixture': ['rail.passengers', 'rail.passenger_km', 'HU']})
    assert [(s['period_from'], s['period_to']) for s in pipeline.sources] == [('2010', '2025'), ('2012', '2014')]
    assert pipeline.coverage['observed'] > 0
