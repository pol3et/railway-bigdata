"""Scoped agentic reads: metadata is separate from exact authorized values."""
from uuid import uuid4

import psycopg
from psycopg.types.json import Jsonb
import pytest


def selector(**patch):
    return dict(metric_id='rail.passenger_km', geos=['AT', 'HU'], period_from='2010',
                period_to='2014', frequency='A', publisher_id=None) | patch


def catalogue(db, ctx, selectors=None):
    return db.execute('SELECT agent_v.ask_catalogue(%s,%s)',
                      (Jsonb(ctx), Jsonb([selector()] if selectors is None else selectors))).fetchone()[0]


def cells(db, ctx, wanted):
    return db.execute('SELECT agent_v.ask_cells(%s,%s)', (Jsonb(ctx), Jsonb(wanted))).fetchone()[0]


def wanted_cell(cat):
    binding = next(b for b in cat['bindings'] if b['binding_key'] == 'eurostat.rail_pa_total.mio_pkm')
    series = next(s for s in cat['series'] if s['dataset_id'] == binding['dataset_id']
                  and s['dimensions']['geo'] == 'AT' and s['dimensions'].items() >= binding['native_filter'].items())
    return dict(binding_version_id=binding['id'], series_id=series['id'], geo='AT', period='2014')


def test_metadata_then_exact_cell_and_capture(db, ctx):
    cat = catalogue(db, ctx)
    assert cat['observations'] and cat['projects'] == []
    assert all('value_num' not in o and 'value_raw' not in o for o in cat['observations'])
    cell = wanted_cell(cat)
    read = cells(db, ctx, [cell])
    assert len(read['observations']) == len(read['captures']) == 1
    row = read['observations'][0]
    assert (row['series_id'], row['period_key']) == (cell['series_id'], cell['period'])
    assert row['value_num'] is not None
    assert read['captures'][0]['record_id'] == row['record_id']
    assert cells(db, ctx, [cell | {'period':'1800'}]) == {'observations':[], 'captures':[]}
    routing = catalogue(db, ctx, [])
    assert routing['series'] and routing['observations'] == []


@pytest.mark.parametrize('patch', [dict(geos=['AT'] * 2), dict(geos=[]), dict(extra=True),
                                  dict(period_to=None), dict(frequency='W')])
def test_invalid_selector_refuses(db, ctx, patch):
    with pytest.raises(psycopg.errors.InvalidParameterValue), db.transaction():
        catalogue(db, ctx, [selector(**patch)])


def test_country_bound_is_forty_without_truncation(db, ctx):
    geos = ['X'+str(i) for i in range(40)]
    assert catalogue(db, ctx, [selector(geos=geos)])['metrics']
    with pytest.raises(psycopg.errors.ProgramLimitExceeded), db.transaction():
        catalogue(db, ctx, [selector(geos=geos+['overflow'])])


def test_country_bound_covers_the_whole_request(db, ctx):
    geos = ['X'+str(i) for i in range(40)]
    with pytest.raises(psycopg.errors.ProgramLimitExceeded), db.transaction():
        catalogue(db, ctx, [selector(geos=geos), selector(geos=['overflow'])])
    cell = wanted_cell(catalogue(db, ctx))
    with pytest.raises(psycopg.errors.ProgramLimitExceeded), db.transaction():
        cells(db, ctx, [cell | {'geo':g} for g in geos+['overflow']])


def test_cell_validation_and_bounds(db, ctx):
    cell = wanted_cell(catalogue(db, ctx))
    for mutation in ({'geo':'HU'}, {'series_id':str(uuid4())}, {'binding_version_id':str(uuid4())}):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            cells(db, ctx, [cell | mutation])
    with pytest.raises(psycopg.errors.InvalidParameterValue), db.transaction():
        cells(db, ctx, [cell, cell])
    with pytest.raises(psycopg.errors.ProgramLimitExceeded), db.transaction():
        cells(db, ctx, [cell] * 50001)


def test_context_and_capabilities_are_enforced(db, ctx):
    for field in ('workspace_id', 'conversation_id', 'agent_run_id'):
        with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
            catalogue(db, ctx | {field:str(uuid4())})
    with pytest.raises(psycopg.errors.InsufficientPrivilege), db.transaction():
        db.execute('SET LOCAL ROLE rail_catalog_reader')
        catalogue(db, ctx)
