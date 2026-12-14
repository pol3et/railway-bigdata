import asyncio

from railway_engine.catalogue.service import CatalogueError
from .test_agentic_planning import fixture,call


def test_unavailable_catalogue_scope_is_feedback_for_a_checked_decline(monkeypatch):
    run, ports, _, _ = fixture(monkeypatch, [call('catalogue_coverage',dict(metric='rail.passenger_km',frequency='M')),
        call('decline',dict(reason='Monthly observations are not held.',alternatives=[]))])
    async def unavailable(*args):raise CatalogueError('NO_BINDING','No supported binding for that frequency')
    ports.catalogue_lookup=unavailable
    outcome=asyncio.run(run())
    assert outcome.unavailable is not None and not ports.compiles
    feedback=[m for m in ports.calls[1][0] if m['role']=='tool'][-1]
    assert 'NO_BINDING' in feedback['content']


def test_repeated_metadata_lookup_reuses_checked_feedback(monkeypatch):
    lookup=call('catalogue_search',dict(lookups=[dict(kind='geo',text='Austria')]))
    run, ports, _, _ = fixture(monkeypatch,[lookup,call('catalogue_search',lookup['tool_call']['arguments']),
        call('decline',dict(reason='No further supported operation.',alternatives=[]))])
    assert asyncio.run(run()).unavailable is not None
    assert len(ports.lookups)==1
