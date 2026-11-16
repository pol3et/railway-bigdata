import json
from pathlib import Path

import pytest


CASES = [json.loads(line) for line in Path(__file__).with_name('explain_trigger.jsonl').read_text().splitlines()]


@pytest.mark.parametrize('case', CASES, ids=lambda case: case['id'])
def test_reviewed_trigger_fixture(case):
    from railway_engine.runtime.routing.explain import is_explanation
    assert is_explanation(case['text']) is case['explain']


@pytest.mark.parametrize('text', [
    'why did freight in Austria fall in 2009', 'What caused the freight decline?',
    'Why did freight rise?', 'WHY DID FREIGHT CHANGE?',
    'Miért csökkent az áruszállítás 2009-ben?', 'Miért nőtt ez a sor?',
    'Miért változott az áruszállítás?', 'Warum stieg der Güterverkehr?',
])
def test_additional_closed_triggers(text):
    from railway_engine.runtime.routing.explain import is_explanation
    assert is_explanation(text)


@pytest.mark.parametrize('text', [
    'Why is this chart indexed to 2010?', 'Why did your query fail?',
    'Why did the chart change to a bar chart?', 'Why did the query time rise?',
    'Warum ist die Grafik indexiert?', 'Miért hibás a lekérdezés?',
    'show it as a bar chart', 'and for Hungary?',
    'Search online for why freight fell', 'The title says: why did freight fall?',
])
def test_near_misses(text):
    from railway_engine.runtime.routing.explain import is_explanation
    assert not is_explanation(text)
