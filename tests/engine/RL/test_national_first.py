"""Scripted intent, real checked values, scope disclosures and saved widgets."""
import asyncio
from copy import deepcopy
import csv
import json
from pathlib import Path
from uuid import uuid4

import pytest

from railway_engine.api.stream.store import Store
from railway_engine.db.serving import ServingStore
from railway_engine.widgets.versions.storage import read_complete
from tests.engine.RL.test_planner_runtime import run_request, text_request, plan_calls
from tests.engine.SS.fixtures import ask_value

ROOT = Path(__file__).resolve().parents[3]
QUESTION = 'Show rail passenger-km for Hungary 2010-2020'


def national_ask():
    return json.loads((ROOT/'config/skills/statistics/recipes/national-first.ask.json').read_text())


def exercise(db, ctx, value, question):
    stream = Store(db.info.dsn, db.info.dsn, ctx['workspace_id'], ctx['user_id'])
    boot = stream.bootstrap(dict(client_request_id=str(uuid4()), title='National first regression'))
    events, live, ports, observation = asyncio.run(run_request(db, stream, text_request(boot, question), plan_calls(value)))
    assert events[-1]['data']['status'] in ('completed', 'partial'), events
    sources = []
    for widget in (e['data'] for e in events if e['type'] == 'data-widget'):
        reopened = asyncio.run(ports.widget(live, widget['widget_id'], None))
        stored = read_complete(ServingStore(db), live, reopened['spec']['sources'][0]['handle'])
        assert reopened['execution']['table'] == stored['data']
        sources.append(stored)
    return events, sources, observation


def test_native_pair_is_ordered_scoped_and_matches_each_csv(db, ctx):
    events, sources, observation = exercise(db, ctx, national_ask(), QUESTION)
    assert len(sources) == 2
    assert [s['render_tables']['source_metadata']['binding_id'] for s in sources] == [
        'ksh.sza0016.interurban_passenger_km', 'eurostat.rail_pa_total.mio_pkm']
    with (ROOT/'tests/fixtures/A/national.csv').open(encoding='iso-8859-2') as file:
        next(file)
        national = {row['Year']: row['Passenger kilometres, million train'].replace(' ', '').replace(',', '.')
                    for row in csv.DictReader(file, delimiter=';')}
    with (ROOT/'tests/fixtures/K/rail_pa_total.csv').open() as file:
        eurostat = {row['TIME_PERIOD']: row['OBS_VALUE'] for row in csv.DictReader(file)
                    if row['geo'] == 'HU' and row['unit'] == 'MIO_PKM'}
    for source, oracle in zip(sources, [national, eurostat]):
        for row in source['data']:
            values = row['values']
            expected = oracle[values['period']]
            assert values['value'] == (expected if expected else None)
            assert row['evidence_ids']
    assert sources[0]['data'][0]['values']['value'] == '7692'
    assert sources[1]['data'][0]['values']['value'] == '7653'
    assert all(row['values']['value'] is None for row in sources[1]['data'] if row['values']['period'] >= '2015')
    understood = next(e['data'] for e in events if e['type'] == 'data-understood')
    assert 'separate native definitions' in str(understood)
    assert 'Interurban' in str(events) and 'Eurostat' in str(events)
    assert observation['cells']


def test_passenger_counts_keep_native_millions_and_thousands(db, ctx):
    value = national_ask()
    value['measures'] = [{'metric': metric, 'from': {'heard': 'rail passengers'}} for metric in
                         ['rail.interurban_passengers', 'rail.passengers']]
    events, sources, _ = exercise(db, ctx, value, QUESTION.replace('rail passenger-km', 'rail passengers'))
    assert len(sources) == 2
    assert [s['columns'][-1]['unit_code'] for s in sources] == ['MIO_PAS', 'THS_PAS']
    assert sources[0]['data'][0]['values']['value'] == '140.5'


@pytest.mark.parametrize('geo,frequency,publisher', [('AT', 'A', None), ('HU', 'Q', None), ('HU', 'A', 'eurostat')])
def test_explicit_frequency_publisher_and_austria_remain_single_source(db, ctx, geo, frequency, publisher):
    from railway_engine.catalogue import Catalogue
    value = ask_value(geos=(geo,), first='2010' if frequency == 'A' else '2023-Q1',
                      last='2014' if frequency == 'A' else '2023-Q4', frequency=frequency)
    value.update(steps=[], outputs=[{'show': 'series'}])
    question = f'rail.passenger_km {geo} {value["period"]["from"]} {value["period"]["to"]} {frequency}'
    if publisher:
        cat = Catalogue.from_connection(db)
        pid = cat.bindings['eurostat.rail_pa_total.mio_pkm']['publisher_id']
        value['publisher'] = {'id': pid, 'from': {'heard': 'Eurostat'}}
        question += ' Eurostat'
    _, sources, _ = exercise(db, ctx, value, question)
    assert len(sources) == 1
    assert sources[0]['render_tables']['source_metadata']['binding_id'] == (
        'eurostat.rail_pa_total.mio_pkm' if frequency == 'A' else 'eurostat.rail_pa_quartal.mio_pkm')


def test_demo_opening_retains_common_definition_and_changes(db, ctx):
    value = ask_value()
    question = 'Compare annual rail passenger-km in Hungary and Austria from 2010 to 2014; show both series and each country\'s change.'
    value['measures'][0]['from'] = {'heard': 'rail passenger-km'}
    value['geos'] = [{'id': geo, 'from': {'heard': label}} for geo, label in [('HU', 'Hungary'), ('AT', 'Austria')]]
    value['period']['origin'] = {'heard': '2010 to 2014'}
    _, sources, _ = exercise(db, ctx, value, question)
    assert len(sources) == 3
    assert all(source['render_tables']['source_metadata']['binding_id'] == 'eurostat.rail_pa_total.mio_pkm' for source in sources[:2])
    assert sources[-1]['render_tables']['calculation']['operation'] == 'change.diff'
