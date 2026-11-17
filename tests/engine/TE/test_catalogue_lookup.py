"""Registry dispatch uses the same frozen catalogue and pinned lookup data."""
import pytest
from railway_engine.calculations.contracts import validator
from railway_engine.tools.evidence.snapshot import load
from test_tools import service


def test_scoped_statistics_snapshot_pins_lookup_data(db, ctx):
    from railway_engine.runtime.loop.statistics_snapshot import freeze_statistics
    from test_snapshot import expiry
    handle, _ = freeze_statistics(db, ctx, 'passenger kilometres in Austria 2010 to 2014', expires_at=expiry())
    assert 'lookup_data' in load(db, ctx, handle)['catalogue']


def test_lookup_tools_are_registered_and_frozen(db, ctx, monkeypatch):
    te = service(db, ctx)
    definitions = {t['name']: t for t in te.tools()}
    assert {'catalogue_search', 'catalogue_coverage'} <= definitions.keys()
    assert 'lookup_data' in load(db, ctx, te.manifest_handle)['catalogue']
    import railway_engine.catalogue.lookup as lookup
    monkeypatch.setattr(lookup, 'load_lookup_data', lambda: pytest.fail('Runtime reread mutable config'))
    result = te.call('catalogue_search', {'lookups': [
        {'text': 'australia', 'kind': 'geo'}, {'text': 'pasengers', 'kind': 'metric'}]}, ctx | {'idempotency_key': 'lookup'})
    assert result['ok'], result
    validator('schema/result.schema.json').validate(result)
    candidates = result['data']['results'][0]['candidates']
    assert candidates[0]['id'] == 'AU' and candidates[0]['held'] is False
    assert result['data']['results'][1]['candidates'][0]['id'] == 'rail.passengers'
    assert len(te.facts(ctx, result['handle'])['rows']) == result['row_count']
    coverage = te.call('catalogue_coverage', dict(metric='rail.passenger_km', geos=['AT', 'HU'],
        geo_set=None, period_from='2010', period_to='2014', frequency='A'), ctx | {'idempotency_key': 'coverage'})
    assert coverage['ok'], coverage
    validator('schema/result.schema.json').validate(coverage)
    assert coverage['data']['cells_observed'] == 10
    assert coverage['data']['binding_id'] == 'eurostat.rail_pa_total.mio_pkm'
    assert len(te.facts(ctx, coverage['handle'])['rows']) == 10


@pytest.mark.parametrize('tool,args', [
    ('catalogue_search', {'lookups': []}),
    ('catalogue_search', {'lookups': [{'text': 'AU', 'kind': 'geo', 'chosen': 'AT'}]}),
    ('catalogue_search', {'lookups': [{'text': 'a', 'kind': 'project'}]}),
    ('catalogue_search', {'lookups': [{'text': 'a', 'kind': 'geo'}] * 9}),
    ('catalogue_coverage', {'metric': 'rail.passenger_km', 'geos': None, 'geo_set': None,
        'period_from': '2025', 'period_to': '2025', 'frequency': 'A'}),
])
def test_strict_lookup_arguments(db, ctx, tool, args):
    assert service(db, ctx).call(tool, args, ctx)['code'] == 'INVALID_ARGUMENT'
