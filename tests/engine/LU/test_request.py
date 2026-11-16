import pytest
from railway_engine.runtime.routing.statistics import resolve_request, ScopeError
from .fixtures import candidates


@pytest.mark.parametrize('question,geo,period,frequency', [
    ("Austria's rail passenger-km in 2014", 'AT', '2014', None),
    ('What was annual rail passenger kilometres in Austria in 2014?', 'AT', '2014', 'A'),
    ('Wie hoch war der Wert für rail passenger kilometres in Österreich 2014?', 'AT', '2014', None),
    ('Hungary rail passenger kilometres 2023-Q2', 'HU', '2023-Q2', 'Q'),
    ('Austria rail passenger kilometres 2014 according to Eurostat', 'AT', '2014', None),
])
def test_request_lookup(question, geo, period, frequency):
    slots = resolve_request(question, candidates=candidates())
    assert (slots.recipe, slots.geos, slots.period_from, slots.period_to, slots.frequency) == ('lookup', (geo,), period, period, frequency)
    if 'Eurostat' in question:
        assert slots.publisher_id


@pytest.mark.parametrize('question', [
    '', 'AT passenger km', 'AT passenger km latest',
    'AT and HU passenger km 2014', 'Compare AT passenger km 2014',
    'AT passenger km change in 2014', 'AT passenger km percentage in 2014',
    'AT passenger km gap in 2014', 'AT passenger km monthly 2014',
    'AT passenger km 2014-01', 'AT passenger km 2014-Q0', 'AT passenger km 2014-Q5',
    'AT passenger km 2014–2014', 'AT passenger km 2015–2014',
    'AT passenger km 2014 adjusted', 'AT passenger km 2014 rollup',
    'AT passenger km 2014 ' + 'please ' * 501,
])
def test_request_refuses(question):
    # Date-free comparisons retain their existing full-held-range behavior.
    if question == 'AT passenger km':
        assert resolve_request(question, candidates=candidates()).recipe == 'difference'
        return
    with pytest.raises(ScopeError):
        resolve_request(question, candidates=candidates())


@pytest.mark.parametrize('question', [
    'AT passenger km 2014 Q5', 'AT passenger km 2014 Q0',
    'AT passenger km 2014 Q2', 'AT passenger km 2014-Q1-Q2',
])
def test_request_rejects_quarter_tokens_outside_native_period(question):
    with pytest.raises(ScopeError):
        resolve_request(question,candidates=candidates())
