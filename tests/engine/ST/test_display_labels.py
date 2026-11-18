"""Human presentation metadata must not rewrite frozen evidence or widget specs."""
import asyncio
from copy import deepcopy
import pytest

from railway_engine.api.evidence.reports import ReportService
from railway_engine.api.stream.projection import client_part
from tests.engine.RL.support import exercise
from tests.engine.ST.test_recovery import db, setup


@pytest.mark.parametrize('publisher,code,title', [
    ('Eurostat', 'rail_pa_total', 'Passengers transported'),
    ('Eurostat', 'rail_pa_quartal', 'Passengers transported (detailed reporting only) — quarterly data'),
    ('Hungarian Central Statistical Office', 'sza0016', 'Interurban passenger transport by mode of transport'),
    ('Unrelated publisher', 'rail_pa_total', 'rail_pa_total'),
    ('Eurostat', 'A descriptive source title', 'A descriptive source title'),
])
def test_titles_resolve_only_registered_publisher_dataset_identities(publisher, code, title):
    from railway_engine.api.stream.labels import source_title
    assert source_title(dict(publisher=publisher, title=code)) == title


def test_gap_api_supplies_display_words_without_changing_the_typed_reason_or_original():
    from tests.engine.RL.test_statistics_gaps import project, missing_result
    result = missing_result(['2025'], reason='not_observed')
    result['data'][0]['cells']['value']['missing_detail'] = None
    answer = project([result])
    original = deepcopy(answer)
    projected = client_part(dict(seq=1, part_id='a:words', type='data-answer', data=answer))
    cell = projected['data']['coverage'][0]['gap']['cells'][0]
    assert cell['missingDetail'] == 'Not reported'
    assert cell['missingReason'] == 'not_observed'
    assert answer == original


def test_dataset_titles_match_for_live_reopened_and_history_without_rewriting_events(db):
    store, boot, admission = setup(db)
    events = asyncio.run(exercise(db, admission['context'], request=admission['request']))
    assert events[-1]['data']['status'] == 'completed'
    original = deepcopy(events)
    for event in events[:-1]:
        store.append(admission['context'], event)
    store.finish(admission['context'], events[-1])
    live = [client_part(event) for event in events]
    saved = store.snapshot(boot['report_id'])
    history = ReportService(store).preview(boot['report_id'], saved['report_version'])
    from railway_engine.api.stream.widget_actions import WidgetActions
    direct = WidgetActions(db).read(store.action_context(boot['conversation_id']),
        saved['widgets'][0]['widget_id'], boot['report_id'])
    assert direct['ok']
    sources = [part['data'] for part in live if part['type'] == 'data-source']
    assert sources and {s['title'] for s in sources} == {'Passengers transported'}
    live_widgets = [part['data'] for part in live if part['type'] == 'data-widget']
    for widgets in (live_widgets, saved['widgets'], history['widgets'], [direct['widget']]):
        titles = {c['title'] for w in widgets for cell in w['cells'] for c in cell['citations']}
        assert titles == {'Passengers transported'}
    assert events == original
    stored = store.read(admission['run_id'])['events']
    assert {e['event']['data']['title'] for e in stored if e['event']['type'] == 'data-source'} == {'rail_pa_total'}
    live_by_id = {p['id']: p for p in live}
    for item in saved['parts']:
        if item['part']['type'] in ('data-source', 'data-widget'):
            assert item['part'] == live_by_id[item['part']['id']]
    assert [w['spec'] for w in saved['widgets']] == [w['data']['spec'] for w in original if w['type'] == 'data-widget']

