from copy import deepcopy
from dataclasses import asdict

from railway_engine.ask.catalogue import ReferenceData
from railway_engine.catalogue.lookup import CatalogueLookup, load_lookup_data
from .fixtures import snapshot


def test_reference_uses_only_copied_turn_assets(monkeypatch):
    snap = snapshot()
    snap['lookup_data'] = load_lookup_data()
    lookup = CatalogueLookup(snap, require_pinned=True)
    expected = deepcopy(lookup.data)
    def forbidden(*args, **kwargs):
        raise AssertionError('Runtime must not read global reference files')
    monkeypatch.setattr('pathlib.Path.read_text', forbidden)
    reference = ReferenceData.from_lookup(lookup)
    lookup.data['geographies']['geographies'].clear()
    lookup.data['territories']['territories'].clear()
    assert reference.geographies == expected['geographies']['geographies']
    assert reference.exact_territories('Australia')[0]['code'] == 'AU'
    assert reference.label('AT') == 'Austria'
    assert 'AT' in reference.members('eu_members', '2025')


def test_neutral_read_type_keeps_legacy_field_order_and_identity():
    from railway_engine.statistics.types import StatisticsReadSpec, ScopeError, MissingScope
    from railway_engine.runtime.routing.statistics import RequestSlots, ScopeError as OldError
    assert RequestSlots is StatisticsReadSpec
    assert OldError is ScopeError
    spec = StatisticsReadSpec('rail.passengers', ('AT',), None, None, None, None, None, (), None)
    assert list(asdict(spec)) == ['metric_id', 'geos', 'period_from', 'period_to', 'frequency',
                                'publisher_id', 'recipe', 'assumptions', 'question']
    assert MissingScope('period').code == 'REQUEST_SCOPE_UNRESOLVED'
