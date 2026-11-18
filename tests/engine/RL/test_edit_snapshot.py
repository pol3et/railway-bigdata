"""A selected chart must not freeze unrelated catalogue observations."""
from datetime import UTC, datetime, timedelta
import os
import time

import psycopg
import pytest
from psycopg.types.json import Jsonb

from railway_engine.tools.evidence.snapshot import freeze, load
from tests.engine.BE.live_fixture import saved_widget
from tests.engine.TF.fixtures import context
from db.tests.TC.conftest import Factory


def publish_unrelated(db, count):
    factory = Factory(db)
    factory.dataset, factory.source = db.execute(
        "SELECT id,source_id FROM core.dataset WHERE publisher_code='rail_pa_total'").fetchone()
    capture = factory.capture(datetime.now(UTC).isoformat())
    edition, evidence, _ = factory.edition(capture=capture)
    reading = factory.reading(edition)
    observations = []
    for i in range(count):
        if i % 100 == 0:
            factory.series = db.execute(
                'INSERT INTO stats.series(dataset_id,series_key,dimensions,unit_code) VALUES(%s,%s,%s,%s) RETURNING id',
                (factory.dataset, f'NOISE.{i}', Jsonb(dict(geo=f'X{i}',freq='A',unit='MIO_PKM')), 'MIO_PKM')).fetchone()[0]
        observations.append(factory.obs(evidence, str(i+1), period=str(1900+i%100)))
    factory.publish(reading, observations=observations, scope_evidence_id=str(evidence))


@pytest.mark.parametrize('append_geos', [(), ('EU27_2020',)])
def test_selected_snapshot_preserves_saved_cells_without_global_observations(db, monkeypatch, append_geos):
    seed, selected = saved_widget(db)
    publish_unrelated(db, int(os.environ.get('RAIL_FOLLOWUP_NOISE_CELLS', '200')))
    ctx = context(db, seed['conversation_id'])
    pin = {key:selected[key] for key in ('widget_id','version','render_hash')}
    execute = psycopg.Connection.execute
    def timed(connection, query, *args, **kwargs):
        started = time.monotonic()
        try:
            return execute(connection, query, *args, **kwargs)
        except psycopg.Error as exc:
            print('SQL FAILURE', str(query)[:160], exc.sqlstate, str(exc), flush=True)
            raise
        finally:
            print('SQL TIME', round(time.monotonic()-started, 3), str(query)[:160], flush=True)
    with monkeypatch.context() as patch:
        patch.setattr(psycopg.Connection, 'execute', timed)
        handle = freeze(db, ctx, widget_ref=pin, append_geos=append_geos,
                        expires_at=(datetime.now(UTC)+timedelta(seconds=45)).isoformat())
    manifest = load(db, ctx, handle)
    assert not any(series['dimensions']['geo'].startswith('X') for series in manifest['catalogue']['series'])
    assert manifest['selected_results']
    assert manifest['widget_ref'] == pin
